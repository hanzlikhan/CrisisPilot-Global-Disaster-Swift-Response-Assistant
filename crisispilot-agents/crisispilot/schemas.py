"""Pydantic schemas shared by every CrisisPilot agent.

All structured LLM outputs and all data crossing node boundaries are defined
here. State stores these models as plain dicts (checkpoint-safe); nodes
re-validate them back into models when they need typed access.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from enum import StrEnum

from pydantic import BaseModel, Field


class HazardType(StrEnum):
    flood = "flood"
    earthquake = "earthquake"
    fire = "fire"
    storm = "storm"
    landslide = "landslide"
    bridge_collapse = "bridge_collapse"
    dam_failure = "dam_failure"
    waterlogging = "waterlogging"
    other = "other"
    unknown = "unknown"


class SourceType(StrEnum):
    official = "official"
    news = "news"
    eyewitness = "eyewitness"
    social_media = "social_media"
    anonymous = "anonymous"
    sensor = "sensor"


class Severity(StrEnum):
    low = "low"
    moderate = "moderate"
    high = "high"
    critical = "critical"


class EvidenceBand(StrEnum):
    strong = "strong"
    moderate = "moderate"
    weak = "weak"
    insufficient = "insufficient"


class Route(StrEnum):
    plan_and_gate = "plan_and_gate"
    human_review = "human_review"
    hold = "hold"
    monitor = "monitor"


class OperatorAction(StrEnum):
    approve = "approve"
    reject = "reject"
    escalate = "escalate"
    proceed = "proceed"
    hold = "hold"


class RequestedAction(StrEnum):
    public_alert = "public_alert"
    resource_allocation = "resource_allocation"
    evacuation = "evacuation"
    monitor_only = "monitor_only"
    none = "none"


class IncidentReport(BaseModel):
    """An incoming disaster report, as received from any source."""

    report_id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    title: str
    description: str
    hazard: HazardType = HazardType.unknown
    location: str | None = None
    source_type: SourceType
    independent_corroborations: int = 0
    reported_minutes_ago: int | None = None
    location_precise: bool = False
    conflicting_reports: bool = False
    requested_action: RequestedAction = RequestedAction.none
    reporter_severity: Severity | None = None


class TriageResult(BaseModel):
    """Structured output of the triage agent."""

    hazard: HazardType
    severity: Severity
    summary: str
    affected_area: str | None = None
    immediate_risks: list[str] = Field(default_factory=list)
    reasoning: str


class EvidenceCheck(BaseModel):
    """One deterministic evidence factor, explained for the operator."""

    name: str
    passed: bool
    detail: str


class NewsItem(BaseModel):
    """One live-news headline returned by Serper, classified for the operator."""

    title: str
    source: str | None = None
    domain: str = ""
    date: str | None = None
    snippet: str = ""
    link: str
    # corroborating | conflicting | unrelated (deterministic keyword match)
    stance: str = "unrelated"


class NewsEvidence(BaseModel):
    """Live-news (Serper) evidence gathered during verification.

    ``status`` is one of: ``ok`` (matching headlines found), ``no_results``,
    ``no_matching_headlines``, ``unavailable`` (search failed — verification
    degraded to rules-only), ``not_configured`` (no SERPER_API_KEY).
    Absence of news never counts against a report.
    """

    status: str
    query: str = ""
    items: list[NewsItem] = Field(default_factory=list)
    # Distinct non-social domains corroborating hazard + location (cap 3).
    independent_corroborating_sources: int = 0
    corroborating_sources: list[str] = Field(default_factory=list)
    conflicting_sources: list[str] = Field(default_factory=list)
    detail: str = ""


class VerificationResult(BaseModel):
    """Output of the verification stage.

    ``band``, ``evidence_score`` and ``route`` always come from the
    deterministic rules in :mod:`crisispilot.verification` — never from the
    LLM. ``evidence_score`` is a heuristic in [0, 1], not a probability.
    ``news`` carries the live-news headlines the rules counted (or why none
    were available), so the operator sees the actual evidence.
    """

    band: EvidenceBand
    evidence_score: float = Field(ge=0.0, le=1.0)
    checks: list[EvidenceCheck] = Field(default_factory=list)
    conflict_detected: bool = False
    route: Route
    reasoning: str
    what_would_change: list[str] = Field(default_factory=list)
    news: NewsEvidence | None = None
    # Corroborations from live news / report + news combined (rules input).
    news_corroborations: int = 0
    total_corroborations: int = 0


class VerificationNarrative(BaseModel):
    """The only part of verification the LLM contributes: explanation text.

    The narrative can never change the band, score or route decided by the
    deterministic rules.
    """

    reasoning: str
    what_would_change: list[str] = Field(default_factory=list)


class ResponsePlan(BaseModel):
    """Structured output of the planning agent (pre-approval draft)."""

    recommended_action: RequestedAction
    alert_headline: str
    alert_message: str
    resource_recommendations: list[str] = Field(default_factory=list)
    safety_guidance: list[str] = Field(default_factory=list)
    reasoning: str


class OperatorDecision(BaseModel):
    """A human operator's decision at a gate or review interrupt."""

    action: OperatorAction
    operator: str = "operator"
    note: str | None = None


class AuditEntry(BaseModel):
    """One immutable audit-trail record."""

    timestamp: datetime = Field(default_factory=lambda: datetime.now(UTC))
    thread_id: str
    actor: str
    action: str
    detail: str


class AlertPayload(BaseModel):
    """The alert handed to the webhook sender after operator approval."""

    headline: str
    message: str
    severity: Severity
    location: str | None = None
    evidence_band: EvidenceBand
    thread_id: str


class DispatchResult(BaseModel):
    """Outcome of a dispatch attempt. ``sent`` is only true on a real POST."""

    sent: bool
    dry_run: bool
    detail: str
