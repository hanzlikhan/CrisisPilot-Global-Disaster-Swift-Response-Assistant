"""Deterministic verification rules: the safety core.

Invariants under test (from SPEC.md):
- missing location / unknown hazard -> insufficient band, hold route
- social_media/anonymous with 0 corroborations -> NEVER plan_and_gate
- conflicting reports -> human_review
- resource_allocation/evacuation with moderate+ evidence -> plan_and_gate
  (the human gate is mandatory, never bypassed)
- weak evidence is "insufficient/unverified", never declared false/fake
"""

from __future__ import annotations

import re

import pytest

from crisispilot.schemas import (
    EvidenceBand,
    HazardType,
    IncidentReport,
    RequestedAction,
    Route,
    Severity,
    SourceType,
    TriageResult,
)
from crisispilot.verification import assess_evidence


def make_report(**overrides) -> IncidentReport:
    base = dict(
        title="River flooding near the main bridge",
        description="Water has entered homes in the riverside settlement.",
        hazard=HazardType.flood,
        location="Riverside settlement, District X",
        source_type=SourceType.official,
        independent_corroborations=3,
        reported_minutes_ago=15,
        location_precise=True,
        conflicting_reports=False,
        requested_action=RequestedAction.public_alert,
        reporter_severity=Severity.high,
    )
    base.update(overrides)
    return IncidentReport(**base)


def make_triage(**overrides) -> TriageResult:
    base = dict(
        hazard=HazardType.flood,
        severity=Severity.high,
        summary="Flooding affecting a riverside settlement.",
        affected_area="Riverside settlement, District X",
        immediate_risks=["rising water", "road cut off"],
        reasoning="Official report with corroboration.",
    )
    base.update(overrides)
    return TriageResult(**base)


# --- Missing basics -> insufficient / hold -----------------------------------


def test_missing_location_is_insufficient_and_held():
    result = assess_evidence(make_report(location=None), make_triage(affected_area=None))
    assert result.band == EvidenceBand.insufficient
    assert result.route == Route.hold


def test_empty_location_is_insufficient_and_held():
    result = assess_evidence(make_report(location=""), make_triage(affected_area=None))
    assert result.band == EvidenceBand.insufficient
    assert result.route == Route.hold


def test_unknown_hazard_is_insufficient_and_held():
    result = assess_evidence(
        make_report(hazard=HazardType.unknown),
        make_triage(hazard=HazardType.unknown),
    )
    assert result.band == EvidenceBand.insufficient
    assert result.route == Route.hold


# --- Uncorroborated social / anonymous -> never plan_and_gate ----------------


@pytest.mark.parametrize("source", [SourceType.social_media, SourceType.anonymous])
@pytest.mark.parametrize(
    "action",
    [
        RequestedAction.public_alert,
        RequestedAction.resource_allocation,
        RequestedAction.evacuation,
        RequestedAction.monitor_only,
        RequestedAction.none,
    ],
)
@pytest.mark.parametrize("severity", [Severity.low, Severity.high, Severity.critical])
def test_uncorroborated_weak_source_never_plans(source, action, severity):
    result = assess_evidence(
        make_report(
            source_type=source,
            independent_corroborations=0,
            requested_action=action,
            reporter_severity=severity,
        ),
        make_triage(severity=severity),
    )
    assert result.route != Route.plan_and_gate
    assert result.route in (Route.hold, Route.monitor, Route.human_review)


@pytest.mark.parametrize("source", [SourceType.social_media, SourceType.anonymous])
def test_uncorroborated_weak_source_is_held_when_alert_requested(source):
    result = assess_evidence(
        make_report(source_type=source, independent_corroborations=0),
        make_triage(),
    )
    assert result.route == Route.hold
    assert result.band in (EvidenceBand.weak, EvidenceBand.insufficient)


# --- Conflicts -> human review ------------------------------------------------


def test_conflicting_reports_go_to_human_review():
    result = assess_evidence(make_report(conflicting_reports=True), make_triage())
    assert result.route == Route.human_review
    assert result.conflict_detected is True


def test_conflict_with_weak_source_still_human_review_not_plan():
    result = assess_evidence(
        make_report(
            source_type=SourceType.social_media,
            independent_corroborations=0,
            conflicting_reports=True,
        ),
        make_triage(),
    )
    assert result.route == Route.human_review


def test_no_conflict_flag_means_no_conflict_detected():
    result = assess_evidence(make_report(conflicting_reports=False), make_triage())
    assert result.conflict_detected is False


# --- Strong evidence + consequential action -> plan, then human gate ---------


@pytest.mark.parametrize(
    "action", [RequestedAction.resource_allocation, RequestedAction.evacuation]
)
def test_consequential_action_with_strong_evidence_plans_and_gates(action):
    result = assess_evidence(make_report(requested_action=action), make_triage())
    assert result.band in (EvidenceBand.moderate, EvidenceBand.strong)
    assert result.route == Route.plan_and_gate


def test_verified_official_flood_plans_and_gates():
    result = assess_evidence(make_report(), make_triage())
    assert result.route == Route.plan_and_gate
    assert result.band in (EvidenceBand.moderate, EvidenceBand.strong)


@pytest.mark.parametrize(
    "action", [RequestedAction.resource_allocation, RequestedAction.evacuation]
)
def test_consequential_action_with_weak_evidence_is_not_planned(action):
    result = assess_evidence(
        make_report(
            source_type=SourceType.anonymous,
            independent_corroborations=0,
            location_precise=False,
            reported_minutes_ago=60 * 24,
            requested_action=action,
        ),
        make_triage(),
    )
    assert result.route != Route.plan_and_gate


# --- Low severity, nothing requested -> monitor -------------------------------


@pytest.mark.parametrize("action", [RequestedAction.none, RequestedAction.monitor_only])
def test_low_severity_no_action_monitors(action):
    result = assess_evidence(
        make_report(requested_action=action, reporter_severity=Severity.low),
        make_triage(severity=Severity.low),
    )
    assert result.route == Route.monitor


# --- Score / band behaviour ----------------------------------------------------


def test_score_is_bounded_and_band_matches_thresholds():
    result = assess_evidence(make_report(), make_triage())
    assert 0.0 <= result.evidence_score <= 1.0
    if result.evidence_score >= 0.75:
        assert result.band == EvidenceBand.strong
    elif result.evidence_score >= 0.5:
        assert result.band == EvidenceBand.moderate
    elif result.evidence_score >= 0.3:
        assert result.band == EvidenceBand.weak
    else:
        assert result.band == EvidenceBand.insufficient


def test_official_source_scores_above_anonymous():
    official = assess_evidence(make_report(), make_triage())
    anonymous = assess_evidence(
        make_report(source_type=SourceType.anonymous, independent_corroborations=0),
        make_triage(),
    )
    assert official.evidence_score > anonymous.evidence_score


def test_corroborations_raise_score():
    none = assess_evidence(
        make_report(source_type=SourceType.eyewitness, independent_corroborations=0),
        make_triage(),
    )
    several = assess_evidence(
        make_report(source_type=SourceType.eyewitness, independent_corroborations=4),
        make_triage(),
    )
    assert several.evidence_score > none.evidence_score


# --- Explanation quality: checks, what-would-change, honest wording ----------


def test_checks_explain_the_assessment():
    result = assess_evidence(make_report(), make_triage())
    assert result.checks, "verification must explain itself check by check"
    for check in result.checks:
        assert check.name
        assert check.detail


def test_weak_evidence_says_what_would_change_it():
    result = assess_evidence(
        make_report(source_type=SourceType.social_media, independent_corroborations=0),
        make_triage(),
    )
    assert result.what_would_change, "held reports must say what evidence is missing"


@pytest.mark.parametrize(
    "report_kwargs",
    [
        dict(source_type=SourceType.social_media, independent_corroborations=0),
        dict(source_type=SourceType.anonymous, independent_corroborations=0),
        dict(location=None),
        dict(hazard=HazardType.unknown),
    ],
)
def test_weak_evidence_is_never_declared_false(report_kwargs):
    triage_kwargs = {}
    if report_kwargs.get("hazard") == HazardType.unknown:
        triage_kwargs["hazard"] = HazardType.unknown
    if "location" in report_kwargs:
        triage_kwargs["affected_area"] = None
    result = assess_evidence(make_report(**report_kwargs), make_triage(**triage_kwargs))
    text = " ".join(
        [result.reasoning, *result.what_would_change]
        + [f"{c.name} {c.detail}" for c in result.checks]
    ).lower()
    # "insufficient/unverified" is the honest label; declaring a report
    # false/fake on weak evidence is exactly what the system must not do.
    assert not re.search(r"\b(is|was|declared|deemed|proven)\s+(false|fake)\b", text)
    assert "fake report" not in text
    assert "false report" not in text
    assert "hoax" not in text
