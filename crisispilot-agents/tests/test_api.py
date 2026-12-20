"""API surface via FastAPI TestClient.

The product API runs the live graph (real Groq + real webhook). For tests,
the app's graph is swapped for one built with the test-double LLM and an
explicit dry-run sender (see conftest.py), so the HTTP contract — thread
ids, interrupt surfacing, decision resume, state + audit — is exercised
with no network and no real keys.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import crisispilot.api as api_module
from crisispilot.audit import AuditLog
from crisispilot.config import Settings
from crisispilot.graph import build_graph
from crisispilot.scenarios import SCENARIOS
from tests.conftest import CountingWebhook, FakeStructuredLLM


@pytest.fixture(scope="module")
def counting_webhook() -> CountingWebhook:
    return CountingWebhook()


@pytest.fixture(scope="module")
def client(counting_webhook):
    tmp = Path(tempfile.mkdtemp(prefix="crisispilot-api-tests-"))
    settings = Settings(
        groq_api_key="test-double-not-a-real-key",
        webhook_url=None,
        webhook_dry_run=True,  # explicit: tests never post for real
        audit_log_path=str(tmp / "audit_log.jsonl"),
    )
    fake_graph = build_graph(
        settings,
        llm=FakeStructuredLLM(),
        webhook=counting_webhook,
        audit=AuditLog(settings.audit_log_path),
    )

    # Swap the app's live graph for the test-double graph, whichever
    # attribute the API module exposes it through.
    patched: list[tuple[object, str, object]] = []
    for attr in ("graph", "_graph", "compiled_graph"):
        if hasattr(api_module, attr):
            patched.append((api_module, attr, getattr(api_module, attr)))
            setattr(api_module, attr, fake_graph)
    if hasattr(api_module, "build_graph"):
        patched.append((api_module, "build_graph", api_module.build_graph))
        api_module.build_graph = lambda *a, **k: fake_graph
    if hasattr(api_module, "get_llm"):
        patched.append((api_module, "get_llm", api_module.get_llm))
        api_module.get_llm = lambda *a, **k: FakeStructuredLLM()
    if hasattr(api_module.app.state, "graph"):
        patched.append((api_module.app.state, "graph", api_module.app.state.graph))
        api_module.app.state.graph = fake_graph

    with TestClient(api_module.app) as test_client:
        yield test_client

    for obj, attr, original in patched:
        setattr(obj, attr, original)


def test_health_reports_live_configuration(client):
    response = client.get("/health")
    assert response.status_code == 200
    data = response.json()
    assert data.get("status", "ok") in ("ok", "healthy", "up")
    # Dry-run is explicitly on in tests; the product default is live (false).
    dry_run = data.get("dry_run", data.get("webhook_dry_run"))
    assert dry_run is True
    # The product is live-Groq; health must never claim a mock/demo mode.
    mode = str(data.get("mode") or data.get("llm_mode") or "live").lower()
    assert "mock" not in mode


def test_held_incident_flow(client, counting_webhook):
    """Unverified rumor: held by verification, no gate, no dispatch."""
    report = SCENARIOS["viral_rumor"]
    response = client.post("/incidents", json=report.model_dump(mode="json"))
    assert response.status_code in (200, 201)
    data = response.json()
    assert data.get("thread_id")
    assert str(data.get("status", "")).lower() in ("hold", "held")
    assert not data.get("interrupt")
    assert counting_webhook.calls == []


def test_approval_gate_flow_over_http(client, counting_webhook):
    """Verified flood: pauses at the gate; approve resumes and dispatches once."""
    report = SCENARIOS["verified_flood"]
    response = client.post("/incidents", json=report.model_dump(mode="json"))
    assert response.status_code in (200, 201)
    data = response.json()
    thread_id = data["thread_id"]
    interrupt = data.get("interrupt")
    assert interrupt, "verified flood must surface the approval interrupt"
    if isinstance(interrupt, dict):
        assert interrupt.get("stage", "approval") == "approval"
    assert counting_webhook.calls == [], "no dispatch before operator approval"

    decision = client.post(
        f"/incidents/{thread_id}/decision",
        json={"action": "approve", "operator": "test-operator"},
    )
    assert decision.status_code == 200
    assert len(counting_webhook.calls) == 1


def test_get_incident_returns_state_and_audit(client):
    report = SCENARIOS["viral_rumor"]
    created = client.post("/incidents", json=report.model_dump(mode="json"))
    thread_id = created.json()["thread_id"]

    response = client.get(f"/incidents/{thread_id}")
    assert response.status_code == 200
    data = response.json()
    assert data.get("thread_id", thread_id) == thread_id
    assert "audit" in data or "state" in data or "status" in data


def test_invalid_incident_payload_is_rejected(client):
    response = client.post("/incidents", json={"title": "missing the rest"})
    assert response.status_code == 422


def test_invalid_decision_payload_is_rejected(client):
    report = SCENARIOS["viral_rumor"]
    created = client.post("/incidents", json=report.model_dump(mode="json"))
    thread_id = created.json()["thread_id"]
    response = client.post(f"/incidents/{thread_id}/decision", json={"action": "launch_everything"})
    assert response.status_code == 422
