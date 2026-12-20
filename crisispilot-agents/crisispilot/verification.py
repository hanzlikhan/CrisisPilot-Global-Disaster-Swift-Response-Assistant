"""Deterministic evidence verification — the safety core of CrisisPilot.

The evidence band, heuristic score and route are decided here by explicit
rules, never by the LLM. The LLM only adds explanatory narrative text on top
(see :mod:`crisispilot.agents`).

Design invariants:

- Missing location or unknown hazard -> band ``insufficient``, route ``hold``.
- Conflicting reports (with basic fields present) -> ``human_review``.
- Social-media / anonymous reports with zero independent corroborations can
  never reach ``plan_and_gate``.
- Weak evidence is described as insufficient/unverified — a report is never
  declared false. Absence of evidence is not evidence of absence.
- Resource allocation and evacuation always pass through the human gate when
  the evidence band is moderate or better; below that they hold / review.
"""

from __future__ import annotations

from crisispilot.schemas import (
    EvidenceBand,
    EvidenceCheck,
    HazardType,
    IncidentReport,
    RequestedAction,
    Route,
    Severity,
    SourceType,
    TriageResult,
    VerificationResult,
)

# Source trust contributes the largest share of the heuristic score.
_SOURCE_TRUST: dict[SourceType, float] = {
    SourceType.official: 0.45,
    SourceType.sensor: 0.40,
    SourceType.news: 0.35,
    SourceType.eyewitness: 0.25,
    SourceType.social_media: 0.12,
    SourceType.anonymous: 0.05,
}

_CORROBORATION_POINTS = 0.10  # per independent corroboration, capped at 3
_CORROBORATION_CAP = 3
_PRECISE_LOCATION_POINTS = 0.10

_BAND_THRESHOLDS: tuple[tuple[float, EvidenceBand], ...] = (
    (0.75, EvidenceBand.strong),
    (0.50, EvidenceBand.moderate),
    (0.30, EvidenceBand.weak),
)

_LOW_TRUST_SOURCES = {SourceType.social_media, SourceType.anonymous}
_GATED_ACTIONS = {RequestedAction.resource_allocation, RequestedAction.evacuation}


def _freshness_points(reported_minutes_ago: int | None) -> tuple[float, str]:
    if reported_minutes_ago is None:
        return 0.05, "report age unknown"
    if reported_minutes_ago <= 60:
        return 0.15, f"reported {reported_minutes_ago} minutes ago (fresh)"
    if reported_minutes_ago <= 360:
        return 0.10, f"reported {reported_minutes_ago} minutes ago"
    if reported_minutes_ago <= 1440:
        return 0.05, f"reported {reported_minutes_ago} minutes ago (ageing)"
    return 0.0, f"reported {reported_minutes_ago} minutes ago (stale)"


def _band_for_score(score: float) -> EvidenceBand:
    for threshold, band in _BAND_THRESHOLDS:
        if score >= threshold:
            return band
    return EvidenceBand.insufficient


def assess_evidence(report: IncidentReport, triage: TriageResult) -> VerificationResult:
    """Assess evidence strength and choose the route, deterministically."""
    checks: list[EvidenceCheck] = []
    what_would_change: list[str] = []

    hazard = triage.hazard if triage.hazard != HazardType.unknown else report.hazard
    location_present = bool(report.location and report.location.strip())
    hazard_known = hazard != HazardType.unknown

    checks.append(
        EvidenceCheck(
            name="location_present",
            passed=location_present,
            detail=(
                f"location given: {report.location}"
                if location_present
                else "no location given; responders cannot be directed anywhere"
            ),
        )
    )
    if not location_present:
        what_would_change.append("A specific location for the incident")

    checks.append(
        EvidenceCheck(
            name="hazard_known",
            passed=hazard_known,
            detail=(
                f"hazard identified: {hazard.value}"
                if hazard_known
                else "hazard type could not be identified from the report"
            ),
        )
    )
    if not hazard_known:
        what_would_change.append("Identification of the hazard type")

    trust = _SOURCE_TRUST[report.source_type]
    checks.append(
        EvidenceCheck(
            name="source_trust",
            passed=report.source_type not in _LOW_TRUST_SOURCES,
            detail=(
                f"source type '{report.source_type.value}' "
                f"(trust contribution {trust:.2f} of the heuristic score)"
            ),
        )
    )
    if report.source_type in _LOW_TRUST_SOURCES:
        what_would_change.append("Confirmation from an official, news, sensor or eyewitness source")

    corroborations = max(report.independent_corroborations, 0)
    corroboration_points = _CORROBORATION_POINTS * min(corroborations, _CORROBORATION_CAP)
    checks.append(
        EvidenceCheck(
            name="independent_corroborations",
            passed=corroborations >= 1,
            detail=(
                f"{corroborations} independent corroboration(s) "
                f"(+{corroboration_points:.2f} to the heuristic score)"
            ),
        )
    )
    if corroborations < 2:
        what_would_change.append("At least two independent corroborating reports")

    freshness_points, freshness_detail = _freshness_points(report.reported_minutes_ago)
    checks.append(
        EvidenceCheck(
            name="freshness",
            passed=freshness_points >= 0.10,
            detail=f"{freshness_detail} (+{freshness_points:.2f} to the heuristic score)",
        )
    )
    if freshness_points < 0.10:
        what_would_change.append("A fresh, time-stamped update from the scene")

    checks.append(
        EvidenceCheck(
            name="location_precision",
            passed=report.location_precise,
            detail=(
                "precise location provided (+0.10 to the heuristic score)"
                if report.location_precise
                else "location is approximate; no precise point given"
            ),
        )
    )
    if location_present and not report.location_precise:
        what_would_change.append("A precise location (landmark, road, or coordinates)")

    checks.append(
        EvidenceCheck(
            name="conflicting_reports",
            passed=not report.conflicting_reports,
            detail=(
                "other reports conflict with this one; a human must reconcile them"
                if report.conflicting_reports
                else "no conflicting reports recorded"
            ),
        )
    )
    if report.conflicting_reports:
        what_would_change.append("Reconciliation of the conflicting reports by an operator")

    score = trust + corroboration_points + freshness_points
    if report.location_precise:
        score += _PRECISE_LOCATION_POINTS
    score = round(min(score, 1.0), 3)

    basic_fields_present = location_present and hazard_known

    if not basic_fields_present:
        # Without a place or a hazard there is nothing actionable yet. Cap the
        # score so it stays consistent with the insufficient band.
        band = EvidenceBand.insufficient
        score = min(score, 0.29)
        route = Route.hold
        missing = []
        if not location_present:
            missing.append("location")
        if not hazard_known:
            missing.append("hazard type")
        reasoning = (
            f"Evidence is insufficient to act: the report is missing "
            f"{' and '.join(missing)}. The report is held as unverified — "
            f"not dismissed — until that information arrives."
        )
    else:
        band = _band_for_score(score)
        if report.conflicting_reports:
            route = Route.human_review
            reasoning = (
                f"Evidence band is {band.value} (heuristic score {score:.2f}), but "
                f"conflicting reports exist, so a human operator must review and "
                f"reconcile them before any plan is made."
            )
        elif band in (EvidenceBand.weak, EvidenceBand.insufficient):
            route = Route.hold
            reasoning = (
                f"Evidence is {band.value} (heuristic score {score:.2f}): a "
                f"{report.source_type.value} source with {corroborations} independent "
                f"corroboration(s) is not enough to plan a response on. The report "
                f"is held as unverified and kept for corroboration."
            )
        elif report.requested_action in _GATED_ACTIONS:
            route = Route.plan_and_gate
            reasoning = (
                f"Evidence band is {band.value} (heuristic score {score:.2f}). "
                f"'{report.requested_action.value}' always requires explicit human "
                f"approval, so the incident goes to planning and then the operator gate."
            )
        elif triage.severity == Severity.low and report.requested_action in (
            RequestedAction.none,
            RequestedAction.monitor_only,
        ):
            route = Route.monitor
            reasoning = (
                f"Evidence band is {band.value} (heuristic score {score:.2f}) and "
                f"severity is low with no alert requested, so the incident is "
                f"monitored rather than escalated."
            )
        else:
            route = Route.plan_and_gate
            reasoning = (
                f"Evidence band is {band.value} (heuristic score {score:.2f}) from a "
                f"{report.source_type.value} source with {corroborations} independent "
                f"corroboration(s). The incident proceeds to planning; a human "
                f"operator must still approve before any alert is sent."
            )

    return VerificationResult(
        band=band,
        evidence_score=score,
        checks=checks,
        conflict_detected=report.conflicting_reports,
        route=route,
        reasoning=reasoning,
        what_would_change=what_would_change,
    )
