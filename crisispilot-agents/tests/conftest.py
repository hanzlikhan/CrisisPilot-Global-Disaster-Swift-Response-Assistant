"""Shared fixtures and TEST DOUBLES.

The product is LIVE: real Groq LLM calls and a real webhook POST after human
approval (see README.md). The fakes in this file exist ONLY so pytest can
verify routing / interrupt / dispatch logic deterministically, offline, and
without spending API quota. They are never imported by product code and
there is no mock/demo mode in the product itself.
"""

from __future__ import annotations

import json
import os
import re
import tempfile

_TMP_DIR = tempfile.mkdtemp(prefix="crisispilot-tests-")

# Test-only placeholder so module-level objects (e.g. the FastAPI app) can be
# constructed without a real key. No network call is ever made with it:
# graph fixtures inject FakeStructuredLLM, and the webhook is dry-run here.
os.environ["GROQ_API_KEY"] = "test-double-not-a-real-key"
os.environ["WEBHOOK_DRY_RUN"] = "true"  # tests never post to a real channel
os.environ.pop("WEBHOOK_URL", None)
os.environ.pop("SERPER_API_KEY", None)
os.environ.pop("CHECKPOINT_DB", None)
os.environ["AUDIT_LOG_PATH"] = os.path.join(_TMP_DIR, "audit_log.jsonl")

import pytest  # noqa: E402

from crisispilot.audit import AuditLog  # noqa: E402
from crisispilot.config import Settings  # noqa: E402
from crisispilot.graph import build_graph  # noqa: E402
from crisispilot.schemas import DispatchResult  # noqa: E402

_HAZARD_KEYWORDS = [
    ("bridge_collapse", ("bridge",)),
    ("dam_failure", ("dam",)),
    ("earthquake", ("earthquake", "quake", "tremor")),
    ("landslide", ("landslide", "mudslide")),
    ("waterlogging", ("waterlog", "standing water")),
    ("fire", ("fire", "blaze", "burning")),
    ("storm", ("storm", "cyclone", "hurricane")),
    ("flood", ("flood", "river", "water entered", "submerged")),
]


def _extract_context(user_prompt: str) -> dict:
    """Merge every fenced ```json block in the prompt into one context dict."""
    context: dict = {}
    for block in re.findall(r"```json\s*(.*?)```", user_prompt, flags=re.DOTALL):
        try:
            parsed = json.loads(block)
        except (json.JSONDecodeError, ValueError):
            continue
        if isinstance(parsed, dict):
            context.update(parsed)
    return context


def _find(context: dict, *keys: str) -> dict:
    for key in keys:
        value = context.get(key)
        if isinstance(value, dict):
            return value
    return {}


class FakeStructuredLLM:
    """TEST DOUBLE ONLY — not product code, never used outside pytest.

    The product calls live Groq (``GroqStructuredLLM``). This double stands
    in for it during tests: it reads the report/triage/verification JSON the
    agents embed in the prompt (fenced ```json block) and builds the
    requested Pydantic schema deterministically by keyword/field rules, so
    graph routing and interrupt behaviour can be tested offline.
    """

    mode = "test-double"

    def invoke_structured(self, schema, system: str, user: str):
        context = _extract_context(user)
        report = _find(context, "report", "incident_report", "incident") or context
        triage = _find(context, "triage", "triage_result")
        verification = _find(context, "verification", "verification_result")
        name = schema.__name__

        if name == "TriageResult":
            return schema(**self._triage_fields(report))
        if name == "VerificationNarrative":
            return schema(**self._narrative_fields(verification))
        if name == "ResponsePlan":
            return schema(**self._plan_fields(report, triage, verification))
        return schema(**self._generic_fields(schema, report, triage, verification))

    # -- deterministic field builders -------------------------------------

    @staticmethod
    def _hazard(report: dict) -> str:
        hazard = str(report.get("hazard") or "unknown")
        if hazard != "unknown":
            return hazard
        text = f"{report.get('title', '')} {report.get('description', '')}".lower()
        for value, keywords in _HAZARD_KEYWORDS:
            if any(word in text for word in keywords):
                return value
        return "unknown"

    @staticmethod
    def _severity(report: dict) -> str:
        if report.get("reporter_severity"):
            return str(report["reporter_severity"])
        text = f"{report.get('title', '')} {report.get('description', '')}".lower()
        if any(w in text for w in ("critical", "collapsed", "trapped", "evacuat")):
            return "critical"
        if any(w in text for w in ("severe", "major", "homes", "entered")):
            return "high"
        if any(w in text for w in ("minor", "small", "slight")):
            return "low"
        return "moderate"

    def _triage_fields(self, report: dict) -> dict:
        hazard = self._hazard(report)
        location = report.get("location")
        return {
            "hazard": hazard,
            "severity": self._severity(report),
            "summary": f"{hazard.replace('_', ' ').title()} reported"
            + (f" at {location}." if location else " (location not stated)."),
            "affected_area": location,
            "immediate_risks": ["harm to people in the affected area"],
            "reasoning": "Test double triage from report fields and keywords.",
        }

    @staticmethod
    def _narrative_fields(verification: dict) -> dict:
        band = verification.get("band", "insufficient")
        route = verification.get("route", "hold")
        return {
            "reasoning": (
                f"Evidence band is {band} and the deterministic route is {route}; "
                "weak evidence means unverified, not false."
            ),
            "what_would_change": verification.get("what_would_change")
            or ["Independent corroboration from an official or news source"],
        }

    def _plan_fields(self, report: dict, triage: dict, verification: dict) -> dict:
        hazard = triage.get("hazard") or self._hazard(report)
        severity = triage.get("severity") or self._severity(report)
        location = report.get("location") or triage.get("affected_area") or "the area"
        action = str(report.get("requested_action") or "none")
        if action in ("none", "monitor_only"):
            action = "public_alert"
        label = str(hazard).replace("_", " ")
        return {
            "recommended_action": action,
            "alert_headline": f"{label.title()} alert: {location}",
            "alert_message": (
                f"A {severity}-severity {label} has been reported at {location}. "
                "Avoid the affected area and follow official guidance."
            ),
            "resource_recommendations": ["Dispatch assessment team", "Stage relief supplies"],
            "safety_guidance": ["Stay away from the affected area", "Follow official updates"],
            "reasoning": "Test double plan templated from hazard, severity, and location.",
        }

    @staticmethod
    def _generic_fields(schema, *sources: dict) -> dict:
        merged: dict = {}
        for source in sources:
            merged.update(source)
        fields = {}
        for field_name, field in schema.model_fields.items():
            if field_name in merged:
                fields[field_name] = merged[field_name]
            elif field.is_required():
                annotation = str(field.annotation)
                fields[field_name] = [] if "list" in annotation else "test double"
        return fields


class CountingWebhook:
    """TEST DOUBLE webhook sender: records calls, sends nothing.

    Lets tests prove dispatch happens exactly once after approval (or not
    at all after reject/escalate) without posting to a real channel.
    """

    def __init__(self) -> None:
        self.calls: list = []

    def send_alert(self, payload) -> DispatchResult:
        self.calls.append(payload)
        return DispatchResult(sent=False, dry_run=True, detail="test double: no message sent")


@pytest.fixture
def fake_llm() -> FakeStructuredLLM:
    return FakeStructuredLLM()


@pytest.fixture
def settings(tmp_path) -> Settings:
    """Settings for tests: placeholder key, explicit dry-run, tmp audit log."""
    return Settings(
        groq_api_key="test-double-not-a-real-key",
        webhook_url=None,
        webhook_dry_run=True,  # explicit: tests must never post for real
        serper_api_key=None,
        checkpoint_db=None,
        audit_log_path=str(tmp_path / "audit_log.jsonl"),
    )


@pytest.fixture
def audit_log(tmp_path) -> AuditLog:
    return AuditLog(str(tmp_path / "audit_log.jsonl"))


@pytest.fixture
def graph(settings, audit_log, fake_llm):
    """Compiled graph with the test-double LLM and real (dry-run) sender."""
    return build_graph(settings, llm=fake_llm, audit=audit_log)


@pytest.fixture
def counting_webhook() -> CountingWebhook:
    return CountingWebhook()


@pytest.fixture
def graph_with_counting_webhook(settings, audit_log, fake_llm, counting_webhook):
    return build_graph(settings, llm=fake_llm, webhook=counting_webhook, audit=audit_log)


def interrupt_payload(state: dict) -> dict | None:
    """Extract the interrupt payload from a run/resume result, if paused.

    LangGraph surfaces a pause as ``state["__interrupt__"]`` (a tuple/list of
    Interrupt objects whose ``.value`` is the payload). Some wrappers may
    expose it as ``state["interrupt"]`` instead; accept both.
    """
    if not isinstance(state, dict):
        return None
    raw = state.get("__interrupt__") or state.get("interrupt")
    if not raw:
        return None
    if isinstance(raw, (list, tuple)):
        if not raw:
            return None
        raw = raw[0]
    value = getattr(raw, "value", raw)
    return value if isinstance(value, dict) else {"value": value}


def state_values(graph, thread_id: str) -> dict:
    """Current checkpointed state values for a thread ({} if unavailable)."""
    try:
        snapshot = graph.get_state({"configurable": {"thread_id": thread_id}})
    except Exception:
        return {}
    values = getattr(snapshot, "values", None)
    return values if isinstance(values, dict) else {}
