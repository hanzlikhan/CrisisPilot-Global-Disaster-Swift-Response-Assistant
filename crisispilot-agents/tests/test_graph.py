"""Graph behaviour: routing, human gate interrupt, dispatch discipline.

Core safety claims under test:
- the 4 canonical scenarios route as specified
- the graph PAUSES at the human gate; nothing is dispatched before approval
- approve -> exactly one (dry-run) dispatch
- reject / escalate -> no dispatch at all
- review proceed -> planning -> approval gate (a second pause)
- resuming twice does not dispatch twice
"""

from __future__ import annotations

import pytest

from crisispilot.graph import resume_incident, run_incident
from crisispilot.scenarios import SCENARIOS
from crisispilot.schemas import OperatorAction, OperatorDecision
from tests.conftest import interrupt_payload, state_values


def decision(action: OperatorAction) -> OperatorDecision:
    return OperatorDecision(action=action, operator="test-operator", note="test")


def route_of(state: dict) -> str | None:
    verification = state.get("verification") or {}
    return verification.get("route")


# --- Scenario catalogue --------------------------------------------------------


def test_canonical_scenarios_exist():
    for key in ("verified_flood", "conflicting_bridge", "viral_rumor", "resource_allocation"):
        assert key in SCENARIOS


# --- Routing for the 4 scenarios ----------------------------------------------


def test_verified_flood_pauses_at_approval_gate(graph):
    state = run_incident(graph, SCENARIOS["verified_flood"], "t-flood")
    payload = interrupt_payload(state)
    assert payload is not None, "verified flood must pause for a human decision"
    assert payload.get("stage") == "approval"
    assert route_of(state) == "plan_and_gate"
    assert state.get("plan"), "a plan must exist before the approval gate"
    assert not state.get("dispatch"), "nothing may dispatch before approval"


def test_conflicting_bridge_pauses_for_human_review(graph):
    state = run_incident(graph, SCENARIOS["conflicting_bridge"], "t-bridge")
    payload = interrupt_payload(state)
    assert payload is not None, "conflicting evidence must pause for human review"
    assert payload.get("stage") == "review"
    assert route_of(state) == "human_review"
    assert not state.get("dispatch")


def test_viral_rumor_is_held_without_interrupt_or_dispatch(graph):
    state = run_incident(graph, SCENARIOS["viral_rumor"], "t-rumor")
    assert interrupt_payload(state) is None
    assert route_of(state) == "hold"
    assert str(state.get("status", "")).lower() in ("hold", "held")
    assert not state.get("dispatch")


def test_resource_allocation_pauses_at_approval_gate(graph):
    state = run_incident(graph, SCENARIOS["resource_allocation"], "t-resource")
    payload = interrupt_payload(state)
    assert payload is not None, "resource allocation must never skip the human gate"
    assert payload.get("stage") == "approval"
    assert route_of(state) == "plan_and_gate"
    assert not state.get("dispatch")


@pytest.mark.parametrize("scenario", ["verified_flood", "resource_allocation"])
def test_approval_interrupt_tells_operator_what_they_decide(graph, scenario):
    state = run_incident(graph, SCENARIOS[scenario], f"t-payload-{scenario}")
    payload = interrupt_payload(state)
    assert payload is not None
    # The operator must see severity, evidence band, the plan, and the
    # actions available to them before deciding.
    assert payload.get("severity")
    assert payload.get("evidence_band") or payload.get("band")
    assert payload.get("plan")
    allowed = payload.get("allowed_actions") or payload.get("actions") or []
    assert "approve" in allowed
    assert "reject" in allowed


# --- Operator decisions ---------------------------------------------------------


def test_approve_dispatches_exactly_once_dry_run(graph_with_counting_webhook, counting_webhook):
    graph = graph_with_counting_webhook
    run_incident(graph, SCENARIOS["verified_flood"], "t-approve")
    assert counting_webhook.calls == [], "no dispatch before the operator approves"

    state = resume_incident(graph, "t-approve", decision(OperatorAction.approve))
    assert len(counting_webhook.calls) == 1
    dispatch = state.get("dispatch") or state_values(graph, "t-approve").get("dispatch")
    assert dispatch, "approved incident must record a dispatch result"
    assert dispatch.get("dry_run") is True
    assert dispatch.get("sent") is False  # dry-run: logged, never sent


def test_reject_never_dispatches(graph_with_counting_webhook, counting_webhook):
    graph = graph_with_counting_webhook
    run_incident(graph, SCENARIOS["verified_flood"], "t-reject")
    state = resume_incident(graph, "t-reject", decision(OperatorAction.reject))
    assert counting_webhook.calls == []
    assert not (state.get("dispatch") or state_values(graph, "t-reject").get("dispatch"))


def test_escalate_never_dispatches_and_marks_status(graph_with_counting_webhook, counting_webhook):
    graph = graph_with_counting_webhook
    run_incident(graph, SCENARIOS["verified_flood"], "t-escalate")
    state = resume_incident(graph, "t-escalate", decision(OperatorAction.escalate))
    assert counting_webhook.calls == []
    status = str(state.get("status") or state_values(graph, "t-escalate").get("status", ""))
    assert "escalat" in status.lower()


def test_review_proceed_goes_to_planning_then_approval_gate(
    graph_with_counting_webhook, counting_webhook
):
    graph = graph_with_counting_webhook
    run_incident(graph, SCENARIOS["conflicting_bridge"], "t-review-proceed")

    state = resume_incident(graph, "t-review-proceed", decision(OperatorAction.proceed))
    payload = interrupt_payload(state)
    assert payload is not None, "proceeding from review must still hit the approval gate"
    assert payload.get("stage") == "approval"
    assert state.get("plan") or state_values(graph, "t-review-proceed").get("plan")
    assert counting_webhook.calls == [], "review proceed is not approval to dispatch"

    resume_incident(graph, "t-review-proceed", decision(OperatorAction.approve))
    assert len(counting_webhook.calls) == 1


@pytest.mark.parametrize("action", [OperatorAction.reject, OperatorAction.hold])
def test_review_reject_or_hold_never_dispatches(
    graph_with_counting_webhook, counting_webhook, action
):
    graph = graph_with_counting_webhook
    thread = f"t-review-{action.value}"
    run_incident(graph, SCENARIOS["conflicting_bridge"], thread)
    state = resume_incident(graph, thread, decision(action))
    assert counting_webhook.calls == []
    assert interrupt_payload(state) is None


def test_double_resume_does_not_double_dispatch(graph_with_counting_webhook, counting_webhook):
    graph = graph_with_counting_webhook
    run_incident(graph, SCENARIOS["verified_flood"], "t-double")
    resume_incident(graph, "t-double", decision(OperatorAction.approve))
    assert len(counting_webhook.calls) == 1

    # A second resume (double-click, retried request, replayed webhook)
    # must not send a second alert. It may no-op or raise — either is
    # acceptable; a second dispatch is not.
    try:
        resume_incident(graph, "t-double", decision(OperatorAction.approve))
    except Exception:
        pass
    assert len(counting_webhook.calls) == 1


# --- Audit trail -----------------------------------------------------------------


def test_run_writes_audit_trail(graph, audit_log):
    run_incident(graph, SCENARIOS["verified_flood"], "t-audit")
    entries = audit_log.read_all("t-audit")
    assert entries, "every run must leave an audit trail"
    for entry in entries:
        assert entry.get("thread_id") == "t-audit"
        assert entry.get("actor")
        assert entry.get("action")
    actors = {str(e.get("actor", "")).lower() for e in entries}
    assert len(actors) >= 2, "audit should show multiple agents/nodes acting"


def test_streaming_yields_node_updates_in_order(graph):
    from crisispilot.graph import stream_incident

    node_order: list[str] = []
    for update in stream_incident(graph, SCENARIOS["verified_flood"], "t-stream"):
        if isinstance(update, dict):
            node_order.extend(k for k in update if not k.startswith("__"))
        elif isinstance(update, (list, tuple)) and update and isinstance(update[-1], dict):
            node_order.extend(k for k in update[-1] if not k.startswith("__"))

    assert node_order, "streaming must yield live node updates"
    # Agents run collect -> verify -> plan -> human gate, in that order.
    positions = {}
    for name in ("intake", "triage", "verification", "planning"):
        assert name in node_order, f"{name} missing from streamed updates: {node_order}"
        positions[name] = node_order.index(name)
    assert (
        positions["intake"]
        < positions["triage"]
        < positions["verification"]
        < positions["planning"]
    )


def test_missing_groq_key_raises_setup_error_with_instructions(tmp_path):
    """Live-first: no key = clear setup error, never a silent fallback."""
    from crisispilot.config import Settings

    try:
        from crisispilot.llm import SetupError, get_llm
    except ImportError:  # SetupError may live with config instead
        from crisispilot.config import SetupError  # type: ignore[attr-defined]
        from crisispilot.llm import get_llm

    settings = Settings(
        groq_api_key=None,
        audit_log_path=str(tmp_path / "audit_log.jsonl"),
    )
    with pytest.raises(SetupError) as excinfo:
        get_llm(settings)
    message = str(excinfo.value)
    assert "GROQ_API_KEY" in message
    assert ".env" in message
