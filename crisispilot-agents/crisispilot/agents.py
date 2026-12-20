"""Agent nodes for the CrisisPilot LangGraph workflow.

Flow: intake -> triage -> verification -> (planning -> human_gate -> dispatch
| human_review | hold | monitor) -> finalize.

Safety properties enforced here:

- Band/route/score come from deterministic rules; the LLM only writes the
  verification narrative, and a narrative that contradicts the rules (or
  declares a report false) is discarded.
- ``dispatch`` is reachable only after an explicit operator ``approve`` at
  the human gate, and it is single-use: a second entry with an existing
  dispatch result is skipped with an audit note.
- ``reject`` and ``escalate`` never dispatch.
- Every node appends audit entries to state and to the AuditLog sink.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from langchain_core.runnables import RunnableConfig
from langgraph.types import interrupt

from crisispilot.config import Settings
from crisispilot.llm import StructuredLLM
from crisispilot.news import SerperNewsClient
from crisispilot.schemas import (
    AlertPayload,
    AuditEntry,
    DispatchResult,
    IncidentReport,
    OperatorAction,
    OperatorDecision,
    ResponsePlan,
    TriageResult,
    VerificationNarrative,
    VerificationResult,
)
from crisispilot.state import CrisisState
from crisispilot.verification import assess_evidence

TRIAGE_SYSTEM = (
    "You are the triage analyst in CrisisPilot, a disaster-response system. "
    "Classify the incident report: hazard type, severity, a one-sentence "
    "summary, the affected area, immediate risks, and your reasoning. Use only "
    "information present in the report; do not invent facts, casualties or "
    "locations. If the hazard cannot be identified, use 'unknown'."
)

VERIFICATION_SYSTEM = (
    "You are the verification analyst in CrisisPilot. Deterministic rules have "
    "already decided the evidence band, heuristic score and route; those are "
    "final and you must not contradict them. Write a clear explanation of why "
    "the evidence is at that level and what additional evidence would change "
    "the assessment. If live-news headlines are provided, you may cite them "
    "by source and date as corroborating or conflicting evidence; search "
    "results are evidence, not ground truth. Never declare a report false "
    "or fake: weak evidence means insufficient/unverified, nothing more."
)

PLANNING_SYSTEM = (
    "You are the response planner in CrisisPilot. Draft a response plan for "
    "the verified incident: the recommended action, a public alert headline "
    "and message, resource recommendations, safety guidance, and reasoning. "
    "The plan is a draft for a human operator who must approve it before "
    "anything is sent. Keep the alert message factual, calm and actionable; "
    "do not invent facts beyond the report and triage provided."
)

_TERMINAL_STATUSES = {
    "dispatched",
    "approved_dry_run",
    "dispatch_not_sent",
    "rejected",
    "escalated",
    "held",
    "monitoring",
    "invalid_decision",
}


def _thread_id(config: RunnableConfig | None) -> str:
    if config:
        configurable = config.get("configurable") or {}
        thread_id = configurable.get("thread_id")
        if thread_id:
            return str(thread_id)
    return "unknown"


def _embed_json(payload: dict) -> str:
    """Embed structured context in a prompt as a fenced JSON block."""
    return "```json\n" + json.dumps(payload, indent=2, default=str) + "\n```"


def _as_decision(raw: Any) -> OperatorDecision:
    if isinstance(raw, OperatorDecision):
        return raw
    if isinstance(raw, str):
        return OperatorDecision(action=OperatorAction(raw))
    return OperatorDecision.model_validate(raw)


@dataclass
class CrisisAgents:
    """Node functions closing over their injected dependencies.

    ``webhook`` must provide ``send_alert(AlertPayload) -> DispatchResult``
    and ``audit`` must provide ``record(AuditEntry)`` (see webhook.py /
    audit.py). Tests inject fakes for both, plus a fake ``llm``.
    """

    settings: Settings
    llm: StructuredLLM
    webhook: Any
    audit: Any
    # Live-news client (Serper). Built from settings when not injected;
    # tests inject a double with a mocked HTTP transport.
    news_client: Any = None

    # -- audit helper ------------------------------------------------------
    def _audit(self, config: RunnableConfig | None, actor: str, action: str, detail: str) -> dict:
        entry = AuditEntry(thread_id=_thread_id(config), actor=actor, action=action, detail=detail)
        if self.audit is not None:
            self.audit.record(entry)
        return entry.model_dump(mode="json")

    @property
    def _model_name(self) -> str:
        return str(getattr(self.llm, "model", getattr(self.llm, "mode", "unknown")))

    # -- nodes -------------------------------------------------------------
    def intake(self, state: CrisisState, config: RunnableConfig = None) -> dict:
        report = IncidentReport.model_validate(state["report"])
        entry = self._audit(
            config,
            "intake",
            "report_received",
            f"Received '{report.title}' from {report.source_type.value} source; "
            f"llm_model={self._model_name}.",
        )
        return {
            "report": report.model_dump(mode="json"),
            "status": "received",
            "llm_model": self._model_name,
            "operator_decision": None,
            "review_decision": None,
            "dispatch": None,
            "audit": [entry],
        }

    def triage(self, state: CrisisState, config: RunnableConfig = None) -> dict:
        report = IncidentReport.model_validate(state["report"])
        user = "Triage this incident report.\n\n" + _embed_json(
            {"report": report.model_dump(mode="json")}
        )
        result = self.llm.invoke_structured(TriageResult, TRIAGE_SYSTEM, user)
        triage = TriageResult.model_validate(result)
        entry = self._audit(
            config,
            "triage_agent",
            "triaged",
            f"Hazard={triage.hazard.value}, severity={triage.severity.value}: {triage.summary}",
        )
        return {
            "triage": triage.model_dump(mode="json"),
            "status": "triaged",
            "audit": [entry],
        }

    def verification(self, state: CrisisState, config: RunnableConfig = None) -> dict:
        report = IncidentReport.model_validate(state["report"])
        triage = TriageResult.model_validate(state["triage"])

        # Live news first: Serper headlines are a first-class evidence
        # input to the deterministic rules (independent corroborating
        # sources count; conflicting headlines force human review). Any
        # search failure degrades to rules-only and is audited honestly.
        news_client = self.news_client or SerperNewsClient(self.settings)
        news = news_client.fetch(report, triage)
        headline_lines = "; ".join(
            f"[{item.stance}] {item.title} ({item.source or item.domain}"
            + (f", {item.date}" if item.date else "")
            + f") {item.link}"
            for item in news.items[:5]
        )
        entries = [
            self._audit(
                config,
                "verification_agent",
                "live_news_search",
                news.detail + (f" Headlines: {headline_lines}" if headline_lines else ""),
            )
        ]

        # Deterministic rules own band / score / route. Always.
        result = assess_evidence(report, triage, news=news)
        entries.append(
            self._audit(
                config,
                "verification_agent",
                "evidence_assessed",
                f"band={result.band.value}, heuristic_score={result.evidence_score:.2f}, "
                f"route={result.route.value}, conflict={result.conflict_detected}, "
                f"news_corroborations={result.news_corroborations}, "
                f"total_corroborations={result.total_corroborations}.",
            )
        )

        # LLM narrative only: explanation text merged over the rule output.
        user = (
            "Explain this verification outcome to the operator. The band, score "
            "and route are final.\n\n"
            + _embed_json(
                {
                    "report": report.model_dump(mode="json"),
                    "triage": triage.model_dump(mode="json"),
                    "verification": result.model_dump(mode="json"),
                }
            )
        )
        try:
            narrative_raw = self.llm.invoke_structured(
                VerificationNarrative, VERIFICATION_SYSTEM, user
            )
            narrative = VerificationNarrative.model_validate(narrative_raw)
            lowered = narrative.reasoning.lower()
            if "false" in lowered or "fake" in lowered:
                entries.append(
                    self._audit(
                        config,
                        "verification_agent",
                        "narrative_discarded",
                        "LLM narrative declared the report false/fake, which the "
                        "rules never do; deterministic reasoning kept instead.",
                    )
                )
            else:
                result = result.model_copy(
                    update={
                        "reasoning": narrative.reasoning,
                        "what_would_change": (
                            narrative.what_would_change or result.what_would_change
                        ),
                    }
                )
        except Exception as exc:  # narrative is optional; rules already decided
            entries.append(
                self._audit(
                    config,
                    "verification_agent",
                    "narrative_unavailable",
                    f"LLM narrative unavailable ({exc}); deterministic reasoning kept. "
                    "Band/route unaffected.",
                )
            )

        return {
            "verification": result.model_dump(mode="json"),
            "status": f"verified:{result.route.value}",
            "audit": entries,
        }

    def planning(self, state: CrisisState, config: RunnableConfig = None) -> dict:
        report = IncidentReport.model_validate(state["report"])
        triage = TriageResult.model_validate(state["triage"])
        verification = VerificationResult.model_validate(state["verification"])
        user = (
            "Draft a response plan for this verified incident. A human operator "
            "must approve it before anything is sent.\n\n"
            + _embed_json(
                {
                    "report": report.model_dump(mode="json"),
                    "triage": triage.model_dump(mode="json"),
                    "verification": verification.model_dump(mode="json"),
                }
            )
        )
        result = self.llm.invoke_structured(ResponsePlan, PLANNING_SYSTEM, user)
        plan = ResponsePlan.model_validate(result)
        entry = self._audit(
            config,
            "planning_agent",
            "plan_drafted",
            f"Recommended action={plan.recommended_action.value}: {plan.alert_headline}",
        )
        return {
            "plan": plan.model_dump(mode="json"),
            "status": "awaiting_approval",
            "audit": [entry],
        }

    def human_gate(self, state: CrisisState, config: RunnableConfig = None) -> dict:
        report = IncidentReport.model_validate(state["report"])
        triage = TriageResult.model_validate(state["triage"])
        verification = VerificationResult.model_validate(state["verification"])
        plan = ResponsePlan.model_validate(state["plan"])

        # NOTE: nothing is audited before interrupt() — the node re-executes
        # on resume, so a pre-interrupt side effect would be recorded twice.
        raw_decision = interrupt(
            {
                "stage": "approval",
                "headline": plan.alert_headline,
                "summary": triage.summary,
                "severity": triage.severity.value,
                "hazard": triage.hazard.value,
                "location": report.location,
                "evidence_band": verification.band.value,
                "evidence_score": verification.evidence_score,
                "route": verification.route.value,
                "plan": plan.model_dump(mode="json"),
                "verification": verification.model_dump(mode="json"),
                "allowed_actions": ["approve", "reject", "escalate"],
                "llm_model": state.get("llm_model", self._model_name),
                "webhook_dry_run": self.settings.webhook_dry_run,
                "instruction": (
                    "Approve to dispatch the alert, reject to close without "
                    "dispatch, or escalate to a senior operator (no dispatch)."
                ),
            }
        )
        decision = _as_decision(raw_decision)
        status = {
            OperatorAction.approve: "approved",
            OperatorAction.reject: "rejected",
            OperatorAction.escalate: "escalated",
        }.get(decision.action, "invalid_decision")
        entry = self._audit(
            config,
            decision.operator,
            f"operator_{decision.action.value}",
            f"Operator decision at approval gate: {decision.action.value}"
            + (f" — {decision.note}" if decision.note else "")
            + (
                ". Alert will be dispatched."
                if decision.action == OperatorAction.approve
                else ". No alert will be dispatched."
            ),
        )
        return {
            "operator_decision": decision.model_dump(mode="json"),
            "status": status,
            "audit": [entry],
        }

    def human_review(self, state: CrisisState, config: RunnableConfig = None) -> dict:
        report = IncidentReport.model_validate(state["report"])
        triage = TriageResult.model_validate(state["triage"])
        verification = VerificationResult.model_validate(state["verification"])

        raw_decision = interrupt(
            {
                "stage": "review",
                "headline": f"Conflicting reports need review: {triage.summary}",
                "summary": triage.summary,
                "severity": triage.severity.value,
                "hazard": triage.hazard.value,
                "location": report.location,
                "evidence_band": verification.band.value,
                "evidence_score": verification.evidence_score,
                "route": verification.route.value,
                "plan": None,
                "report": report.model_dump(mode="json"),
                "verification": verification.model_dump(mode="json"),
                "allowed_actions": ["proceed", "reject", "hold"],
                "llm_model": state.get("llm_model", self._model_name),
                "instruction": (
                    "Reports conflict. Proceed to planning (the approval gate "
                    "still applies), reject to close, or hold for more evidence."
                ),
            }
        )
        decision = _as_decision(raw_decision)
        status = {
            OperatorAction.proceed: "review_proceed",
            OperatorAction.reject: "rejected",
            OperatorAction.hold: "held",
        }.get(decision.action, "invalid_decision")
        entry = self._audit(
            config,
            decision.operator,
            f"review_{decision.action.value}",
            f"Operator decision at evidence review: {decision.action.value}"
            + (f" — {decision.note}" if decision.note else "")
            + ".",
        )
        return {
            "review_decision": decision.model_dump(mode="json"),
            "status": status,
            "audit": [entry],
        }

    def dispatch(self, state: CrisisState, config: RunnableConfig = None) -> dict:
        # Single-use: never dispatch twice for the same incident thread.
        if state.get("dispatch"):
            entry = self._audit(
                config,
                "dispatch_agent",
                "dispatch_skipped",
                "Dispatch already recorded for this incident; skipping to "
                "prevent a duplicate alert.",
            )
            return {"audit": [entry]}

        report = IncidentReport.model_validate(state["report"])
        triage = TriageResult.model_validate(state["triage"])
        verification = VerificationResult.model_validate(state["verification"])
        plan = ResponsePlan.model_validate(state["plan"])
        payload = AlertPayload(
            headline=plan.alert_headline,
            message=plan.alert_message,
            severity=triage.severity,
            location=report.location,
            evidence_band=verification.band,
            thread_id=_thread_id(config),
        )
        try:
            raw_result = self.webhook.send_alert(payload)
            result = DispatchResult.model_validate(raw_result)
        except Exception as exc:  # webhook must never crash the graph
            result = DispatchResult(
                sent=False,
                dry_run=self.settings.webhook_dry_run,
                detail=f"Webhook dispatch failed: {exc}",
            )

        if result.sent:
            status = "dispatched"
        elif result.dry_run:
            status = "approved_dry_run"
        else:
            # Includes "no webhook_url configured": never pretend it sent.
            status = "dispatch_not_sent"
        entry = self._audit(
            config,
            "dispatch_agent",
            "alert_dispatched" if result.sent else "alert_not_sent",
            f"sent={result.sent}, dry_run={result.dry_run}: {result.detail}",
        )
        return {
            "dispatch": result.model_dump(mode="json"),
            "status": status,
            "audit": [entry],
        }

    def hold(self, state: CrisisState, config: RunnableConfig = None) -> dict:
        verification = VerificationResult.model_validate(state["verification"])
        entry = self._audit(
            config,
            "verification_agent",
            "held",
            f"Incident held as unverified (band={verification.band.value}). "
            f"Would change with: {'; '.join(verification.what_would_change) or 'more evidence'}.",
        )
        return {"status": "held", "audit": [entry]}

    def monitor(self, state: CrisisState, config: RunnableConfig = None) -> dict:
        entry = self._audit(
            config,
            "verification_agent",
            "monitoring",
            "Low severity with no alert requested; incident placed under monitoring.",
        )
        return {"status": "monitoring", "audit": [entry]}

    def finalize(self, state: CrisisState, config: RunnableConfig = None) -> dict:
        status = state.get("status", "completed")
        if status not in _TERMINAL_STATUSES:
            status = "completed"
        entry = self._audit(config, "system", "finalized", f"Incident closed with status={status}.")
        return {"status": status, "audit": [entry]}


# -- conditional routing -----------------------------------------------------


def route_after_verification(state: CrisisState) -> str:
    return VerificationResult.model_validate(state["verification"]).route.value


def route_after_gate(state: CrisisState) -> str:
    decision = state.get("operator_decision") or {}
    # Only an explicit approve can reach dispatch. Reject/escalate/anything
    # else finalizes without dispatching.
    return "dispatch" if decision.get("action") == OperatorAction.approve.value else "finalize"


def route_after_review(state: CrisisState) -> str:
    decision = state.get("review_decision") or {}
    return "planning" if decision.get("action") == OperatorAction.proceed.value else "finalize"
