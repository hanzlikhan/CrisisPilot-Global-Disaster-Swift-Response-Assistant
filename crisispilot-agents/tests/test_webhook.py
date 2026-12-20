"""Webhook sender: live by default, dry-run only when explicitly enabled.

- no WEBHOOK_URL -> sent=False with a clear setup detail (never crash,
  never pretend it sent)
- WEBHOOK_DRY_RUN=true (explicit opt-in) -> logged, not posted
- live POST is exercised through httpx test doubles (MockTransport /
  monkeypatch) — no network, no real Discord channel.
"""

from __future__ import annotations

import httpx
import pytest

from crisispilot.config import Settings
from crisispilot.schemas import AlertPayload, EvidenceBand, Severity
from crisispilot.webhook import WebhookSender

WEBHOOK_URL = "https://discord.com/api/webhooks/000000000000000000/test-double-token"


def make_payload() -> AlertPayload:
    return AlertPayload(
        headline="Flood alert: Riverside settlement",
        message="Water has entered homes. Avoid the area and follow official guidance.",
        severity=Severity.high,
        location="Riverside settlement, District X",
        evidence_band=EvidenceBand.strong,
        thread_id="t-webhook",
    )


def make_settings(tmp_path, **overrides) -> Settings:
    base = dict(
        groq_api_key="test-double-not-a-real-key",
        webhook_url=None,
        webhook_dry_run=False,
        audit_log_path=str(tmp_path / "audit_log.jsonl"),
    )
    base.update(overrides)
    return Settings(**base)


# --- Defaults: live, not dry-run ------------------------------------------------


def test_dry_run_defaults_to_false(tmp_path, monkeypatch):
    monkeypatch.delenv("WEBHOOK_DRY_RUN", raising=False)
    monkeypatch.delenv("WEBHOOK_URL", raising=False)
    settings = Settings(
        groq_api_key="test-double-not-a-real-key",
        _env_file=None,
        audit_log_path=str(tmp_path / "audit_log.jsonl"),
    )
    assert settings.webhook_dry_run is False


def test_no_webhook_url_reports_not_sent_with_setup_detail(tmp_path):
    sender = WebhookSender(make_settings(tmp_path, webhook_url=None, webhook_dry_run=False))
    result = sender.send_alert(make_payload())
    assert result.sent is False
    assert result.dry_run is False
    detail = result.detail.lower()
    assert "webhook" in detail
    assert any(word in detail for word in ("not set", "missing", "configure", ".env", "url"))


# --- Explicit dry-run -------------------------------------------------------------


def test_explicit_dry_run_does_not_post(tmp_path, monkeypatch):
    def explode(*args, **kwargs):  # pragma: no cover - must never be called
        raise AssertionError("dry-run must not touch the network")

    monkeypatch.setattr(httpx, "post", explode)
    monkeypatch.setattr(httpx, "Client", explode)

    sender = WebhookSender(make_settings(tmp_path, webhook_url=WEBHOOK_URL, webhook_dry_run=True))
    result = sender.send_alert(make_payload())
    assert result.sent is False
    assert result.dry_run is True
    assert "dry" in result.detail.lower()


# --- Live POST via httpx test doubles ----------------------------------------------


def install_fake_httpx(monkeypatch, handler) -> list[httpx.Request]:
    """Route both httpx.post and httpx.Client through a MockTransport."""
    requests: list[httpx.Request] = []

    def recording_handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return handler(request)

    transport = httpx.MockTransport(recording_handler)
    real_client = httpx.Client

    def fake_post(url, **kwargs):
        kwargs.pop("timeout", None)
        with real_client(transport=transport) as client:
            return client.post(url, **kwargs)

    def fake_client(*args, **kwargs):
        kwargs["transport"] = transport
        return real_client(*args, **kwargs)

    monkeypatch.setattr(httpx, "post", fake_post)
    monkeypatch.setattr(httpx, "Client", fake_client)
    return requests


def test_live_post_success(tmp_path, monkeypatch):
    requests = install_fake_httpx(monkeypatch, lambda request: httpx.Response(204, request=request))
    sender = WebhookSender(make_settings(tmp_path, webhook_url=WEBHOOK_URL, webhook_dry_run=False))
    result = sender.send_alert(make_payload())

    assert result.sent is True
    assert result.dry_run is False
    assert len(requests) == 1
    assert str(requests[0].url) == WEBHOOK_URL
    body = requests[0].content.decode()
    assert "Flood alert" in body  # headline reaches Discord (embed or content)


def test_live_post_http_failure_is_reported_not_raised(tmp_path, monkeypatch):
    requests = install_fake_httpx(monkeypatch, lambda request: httpx.Response(500, request=request))
    sender = WebhookSender(make_settings(tmp_path, webhook_url=WEBHOOK_URL, webhook_dry_run=False))
    result = sender.send_alert(make_payload())

    assert result.sent is False
    assert result.dry_run is False
    assert result.detail
    assert len(requests) >= 2  # retried before giving up


def test_live_post_network_error_is_reported_not_raised(tmp_path, monkeypatch):
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused (test double)", request=request)

    install_fake_httpx(monkeypatch, handler)
    sender = WebhookSender(make_settings(tmp_path, webhook_url=WEBHOOK_URL, webhook_dry_run=False))
    result = sender.send_alert(make_payload())  # must never raise into the graph
    assert result.sent is False
    assert result.detail


@pytest.mark.parametrize("status", [400, 401, 404])
def test_live_post_client_errors_are_not_sent(tmp_path, monkeypatch, status):
    install_fake_httpx(monkeypatch, lambda request: httpx.Response(status, request=request))
    sender = WebhookSender(make_settings(tmp_path, webhook_url=WEBHOOK_URL, webhook_dry_run=False))
    result = sender.send_alert(make_payload())
    assert result.sent is False
    assert result.dry_run is False
