"""Schema validation: enums, defaults, required fields, score bounds."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from crisispilot.schemas import (
    AlertPayload,
    AuditEntry,
    DispatchResult,
    EvidenceBand,
    EvidenceCheck,
    HazardType,
    IncidentReport,
    OperatorAction,
    OperatorDecision,
    RequestedAction,
    ResponsePlan,
    Route,
    Severity,
    SourceType,
    TriageResult,
    VerificationResult,
)


def test_enum_values_match_spec():
    assert {e.value for e in HazardType} == {
        "flood",
        "earthquake",
        "fire",
        "storm",
        "landslide",
        "bridge_collapse",
        "dam_failure",
        "waterlogging",
        "other",
        "unknown",
    }
    assert {e.value for e in SourceType} == {
        "official",
        "news",
        "eyewitness",
        "social_media",
        "anonymous",
        "sensor",
    }
    assert {e.value for e in Severity} == {"low", "moderate", "high", "critical"}
    assert {e.value for e in EvidenceBand} == {"strong", "moderate", "weak", "insufficient"}
    assert {e.value for e in Route} == {"plan_and_gate", "human_review", "hold", "monitor"}
    assert {e.value for e in OperatorAction} == {
        "approve",
        "reject",
        "escalate",
        "proceed",
        "hold",
    }
    assert {e.value for e in RequestedAction} == {
        "public_alert",
        "resource_allocation",
        "evacuation",
        "monitor_only",
        "none",
    }


def test_incident_report_defaults():
    report = IncidentReport(
        title="Flood report",
        description="Water rising near the bridge.",
        source_type=SourceType.eyewitness,
    )
    assert report.report_id  # uuid generated
    assert report.hazard == HazardType.unknown
    assert report.location is None
    assert report.independent_corroborations == 0
    assert report.location_precise is False
    assert report.conflicting_reports is False
    assert report.requested_action == RequestedAction.none
    assert report.reporter_severity is None


def test_incident_report_ids_are_unique():
    kwargs = dict(title="t", description="d", source_type=SourceType.news)
    assert IncidentReport(**kwargs).report_id != IncidentReport(**kwargs).report_id


@pytest.mark.parametrize("missing", ["title", "description", "source_type"])
def test_incident_report_required_fields(missing):
    kwargs = dict(title="t", description="d", source_type=SourceType.news)
    del kwargs[missing]
    with pytest.raises(ValidationError):
        IncidentReport(**kwargs)


@pytest.mark.parametrize(
    "field,value",
    [
        ("hazard", "meteor"),
        ("source_type", "carrier_pigeon"),
        ("requested_action", "send_everything"),
        ("reporter_severity", "apocalyptic"),
        ("independent_corroborations", "many"),
    ],
)
def test_incident_report_rejects_invalid_values(field, value):
    kwargs = dict(title="t", description="d", source_type=SourceType.news)
    kwargs[field] = value
    with pytest.raises(ValidationError):
        IncidentReport(**kwargs)


def test_string_values_coerce_to_enums():
    report = IncidentReport(
        title="t",
        description="d",
        hazard="flood",
        source_type="official",
        requested_action="evacuation",
        reporter_severity="critical",
    )
    assert report.hazard == HazardType.flood
    assert report.source_type == SourceType.official
    assert report.requested_action == RequestedAction.evacuation
    assert report.reporter_severity == Severity.critical


def test_triage_and_plan_round_trip_through_dict():
    triage = TriageResult(
        hazard=HazardType.flood,
        severity=Severity.high,
        summary="Flooding in the settlement.",
        affected_area="Riverside settlement",
        immediate_risks=["rising water"],
        reasoning="Official source, corroborated.",
    )
    assert TriageResult.model_validate(triage.model_dump()) == triage

    plan = ResponsePlan(
        recommended_action=RequestedAction.public_alert,
        alert_headline="Flood alert",
        alert_message="Avoid the riverside area.",
        resource_recommendations=["assessment team"],
        safety_guidance=["move to higher ground"],
        reasoning="Strong evidence, high severity.",
    )
    assert ResponsePlan.model_validate(plan.model_dump()) == plan


def make_verification(**overrides) -> VerificationResult:
    base = dict(
        band=EvidenceBand.strong,
        evidence_score=0.9,
        checks=[EvidenceCheck(name="source", passed=True, detail="official source")],
        conflict_detected=False,
        route=Route.plan_and_gate,
        reasoning="Strong, corroborated evidence.",
        what_would_change=[],
    )
    base.update(overrides)
    return VerificationResult(**base)


@pytest.mark.parametrize("score", [-0.1, 1.1, 2.0])
def test_evidence_score_must_be_within_0_and_1(score):
    with pytest.raises(ValidationError):
        make_verification(evidence_score=score)


@pytest.mark.parametrize("score", [0.0, 0.5, 1.0])
def test_evidence_score_bounds_are_inclusive(score):
    assert make_verification(evidence_score=score).evidence_score == score


def test_operator_decision_defaults():
    decision = OperatorDecision(action=OperatorAction.approve)
    assert decision.operator == "operator"
    assert decision.note is None


def test_operator_decision_rejects_unknown_action():
    with pytest.raises(ValidationError):
        OperatorDecision(action="launch_everything")


def test_audit_entry_and_alert_payload():
    entry = AuditEntry(
        timestamp=datetime.now(UTC),
        thread_id="t-1",
        actor="triage",
        action="triaged",
        detail="severity=high",
    )
    assert entry.thread_id == "t-1"

    payload = AlertPayload(
        headline="Flood alert",
        message="Avoid the area.",
        severity=Severity.high,
        location="Riverside settlement",
        evidence_band=EvidenceBand.strong,
        thread_id="t-1",
    )
    assert payload.evidence_band == EvidenceBand.strong

    result = DispatchResult(sent=False, dry_run=True, detail="dry-run: logged only")
    assert result.sent is False and result.dry_run is True
