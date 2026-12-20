"""LangGraph wiring for CrisisPilot, plus run/resume/stream helpers.

``build_graph`` accepts injected dependencies (``llm``, ``webhook``,
``audit``, ``checkpointer``) so tests can substitute fakes; with no
injection it builds the real live system from settings — which means a
missing ``GROQ_API_KEY`` raises :class:`crisispilot.llm.SetupError` here,
loudly, instead of falling back to anything.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from typing import Any

from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command

from crisispilot.agents import (
    CrisisAgents,
    route_after_gate,
    route_after_review,
    route_after_verification,
)
from crisispilot.config import Settings
from crisispilot.llm import get_llm
from crisispilot.schemas import IncidentReport, OperatorDecision, Route
from crisispilot.state import CrisisState


def _default_checkpointer(settings: Settings):
    if settings.checkpoint_db:
        from langgraph.checkpoint.sqlite import SqliteSaver

        conn = sqlite3.connect(settings.checkpoint_db, check_same_thread=False)
        saver = SqliteSaver(conn)
        saver.setup()
        return saver
    return MemorySaver()


def build_graph(
    settings: Settings,
    llm: Any = None,
    webhook: Any = None,
    audit: Any = None,
    checkpointer: Any = None,
    news_client: Any = None,
):
    """Build and compile the CrisisPilot graph.

    Defaults are the real components: live Groq LLM, real webhook sender,
    JSONL audit log, in-memory (or SQLite) checkpointer.
    """
    if llm is None:
        llm = get_llm(settings)  # raises SetupError if no GROQ_API_KEY
    if webhook is None:
        from crisispilot.webhook import WebhookSender

        webhook = WebhookSender(settings)
    if audit is None:
        from crisispilot.audit import AuditLog

        audit = AuditLog(settings.audit_log_path)
    if checkpointer is None:
        checkpointer = _default_checkpointer(settings)

    agents = CrisisAgents(
        settings=settings, llm=llm, webhook=webhook, audit=audit, news_client=news_client
    )

    builder = StateGraph(CrisisState)
    builder.add_node("intake", agents.intake)
    builder.add_node("triage", agents.triage)
    builder.add_node("verification", agents.verification)
    builder.add_node("planning", agents.planning)
    builder.add_node("human_gate", agents.human_gate)
    builder.add_node("human_review", agents.human_review)
    builder.add_node("dispatch", agents.dispatch)
    builder.add_node("hold", agents.hold)
    builder.add_node("monitor", agents.monitor)
    builder.add_node("finalize", agents.finalize)

    builder.add_edge(START, "intake")
    builder.add_edge("intake", "triage")
    builder.add_edge("triage", "verification")
    builder.add_conditional_edges(
        "verification",
        route_after_verification,
        {
            Route.plan_and_gate.value: "planning",
            Route.human_review.value: "human_review",
            Route.hold.value: "hold",
            Route.monitor.value: "monitor",
        },
    )
    builder.add_edge("planning", "human_gate")
    builder.add_conditional_edges(
        "human_gate",
        route_after_gate,
        {"dispatch": "dispatch", "finalize": "finalize"},
    )
    builder.add_conditional_edges(
        "human_review",
        route_after_review,
        {"planning": "planning", "finalize": "finalize"},
    )
    builder.add_edge("dispatch", "finalize")
    builder.add_edge("hold", END)
    builder.add_edge("monitor", END)
    builder.add_edge("finalize", END)

    return builder.compile(checkpointer=checkpointer)


def _config(thread_id: str) -> dict:
    return {"configurable": {"thread_id": thread_id}}


def _initial_state(report: IncidentReport | dict) -> dict:
    model = report if isinstance(report, IncidentReport) else IncidentReport.model_validate(report)
    return {"report": model.model_dump(mode="json"), "audit": []}


def run_incident(graph: Any, report: IncidentReport | dict, thread_id: str) -> dict:
    """Run one incident until it finishes or pauses at a human interrupt.

    The returned dict is the graph state; when paused it also contains an
    ``__interrupt__`` entry whose value is the operator payload.
    """
    return graph.invoke(_initial_state(report), config=_config(thread_id))


def resume_incident(graph: Any, thread_id: str, decision: OperatorDecision | dict) -> dict:
    """Resume a paused incident with the operator's decision."""
    model = (
        decision
        if isinstance(decision, OperatorDecision)
        else OperatorDecision.model_validate(decision)
    )
    return graph.invoke(Command(resume=model.model_dump(mode="json")), config=_config(thread_id))


def stream_incident(graph: Any, report: IncidentReport | dict, thread_id: str) -> Iterator[dict]:
    """Stream live node updates for one incident, in execution order.

    Yields ``{node_name: state_update}`` dicts as each agent finishes, and a
    final ``{"__interrupt__": (...)}`` update if the graph pauses for the
    operator. This is the real-time surface the CLI prints step by step.
    (Token streaming is not used: structured-output calls return whole
    schema instances, so node updates are the clean streaming unit.)
    """
    yield from graph.stream(
        _initial_state(report), config=_config(thread_id), stream_mode="updates"
    )


def stream_resume(graph: Any, thread_id: str, decision: OperatorDecision | dict) -> Iterator[dict]:
    """Stream live node updates while resuming a paused incident."""
    model = (
        decision
        if isinstance(decision, OperatorDecision)
        else OperatorDecision.model_validate(decision)
    )
    yield from graph.stream(
        Command(resume=model.model_dump(mode="json")),
        config=_config(thread_id),
        stream_mode="updates",
    )


def incident_state(graph: Any, thread_id: str) -> dict:
    """Return the current checkpointed state values for a thread."""
    snapshot = graph.get_state(_config(thread_id))
    return dict(snapshot.values) if snapshot and snapshot.values else {}
