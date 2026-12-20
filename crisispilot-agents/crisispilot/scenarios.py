"""Sample incident reports for the CrisisPilot demo.

These are fictional SAMPLE REPORTS — input data only. They are processed by
the real agents (live Groq calls, deterministic verification rules, human
gate, real webhook after approval); nothing about the processing is faked.

Expected routing under the verification rules in ``verification.py``:

===================  ===============  =====================================
Key                  Route            Why
===================  ===============  =====================================
verified_flood       plan_and_gate    Official source, corroborated, fresh
conflicting_bridge   human_review     Reports conflict on the same bridge
viral_rumor          hold             Social media, zero corroborations
resource_allocation  plan_and_gate    Official shelter request, corroborated
low_waterlogging     monitor          Low severity, monitor-only request
old_screenshot       hold             Social media, stale, uncorroborated
===================  ===============  =====================================

Weak evidence is labelled unverified/insufficient — never declared false.
"""

from __future__ import annotations

from crisispilot.schemas import (
    HazardType,
    IncidentReport,
    RequestedAction,
    Severity,
    SourceType,
)

_SAMPLE = "[Sample report — fictional data] "

SCENARIOS: dict[str, IncidentReport] = {
    "verified_flood": IncidentReport(
        report_id="sample-verified-flood",
        title="Riverfront district flooding, residents trapped on rooftops",
        description=(
            _SAMPLE + "The district disaster management office reports the river has "
            "breached its bank near Riverfront District. Flood water is rising "
            "through residential streets, several homes are inundated, and "
            "residents are trapped on rooftops awaiting rescue boats. Two "
            "neighbouring union councils and the local rescue service confirm "
            "the same water levels independently."
        ),
        hazard=HazardType.flood,
        location="Riverfront District, near the main embankment breach",
        source_type=SourceType.official,
        independent_corroborations=3,
        reported_minutes_ago=20,
        location_precise=True,
        conflicting_reports=False,
        requested_action=RequestedAction.public_alert,
        reporter_severity=Severity.high,
    ),
    "conflicting_bridge": IncidentReport(
        report_id="sample-conflicting-bridge",
        title="Conflicting reports on Mill Road bridge collapse",
        description=(
            _SAMPLE + "One eyewitness reports the Mill Road bridge deck has collapsed "
            "into the canal with a vehicle in the water. A second report from "
            "the same area says the bridge is intact and traffic is still "
            "crossing, with only a damaged railing. The two accounts cannot "
            "both be right and no official source has confirmed either yet."
        ),
        hazard=HazardType.bridge_collapse,
        location="Mill Road bridge over the canal",
        source_type=SourceType.eyewitness,
        independent_corroborations=1,
        reported_minutes_ago=45,
        location_precise=True,
        conflicting_reports=True,
        requested_action=RequestedAction.public_alert,
        reporter_severity=Severity.high,
    ),
    "viral_rumor": IncidentReport(
        report_id="sample-viral-rumor",
        title="Viral post claims dam wall has cracked",
        description=(
            _SAMPLE + "A social media post spreading quickly claims the upstream dam "
            "wall has cracked and a flood wave is coming. The post has no "
            "named source, no timestamped photo, and no official or news "
            "outlet has reported anything similar. The claim is unverified; "
            "it has not been shown to be false either."
        ),
        hazard=HazardType.dam_failure,
        location="Upstream dam, exact section not stated",
        source_type=SourceType.social_media,
        independent_corroborations=0,
        reported_minutes_ago=180,
        location_precise=False,
        conflicting_reports=False,
        requested_action=RequestedAction.public_alert,
        reporter_severity=Severity.critical,
    ),
    "resource_allocation": IncidentReport(
        report_id="sample-resource-allocation",
        title="Relief camp requests boats, tents and medical team",
        description=(
            _SAMPLE + "The district relief coordinator requests resource allocation "
            "for the Government High School relief camp: four rescue boats, "
            "200 tents, drinking water for roughly 1,500 displaced people, "
            "and a mobile medical team. The camp register and two field "
            "teams confirm the headcount and shortages independently."
        ),
        hazard=HazardType.flood,
        location="Government High School relief camp, Riverfront District",
        source_type=SourceType.official,
        independent_corroborations=2,
        reported_minutes_ago=30,
        location_precise=True,
        conflicting_reports=False,
        requested_action=RequestedAction.resource_allocation,
        reporter_severity=Severity.high,
    ),
    "low_waterlogging": IncidentReport(
        report_id="sample-low-waterlogging",
        title="Minor waterlogging on market street after rain",
        description=(
            _SAMPLE + "Local news reports ankle-deep waterlogging on Market Street "
            "after overnight rain. Shops are open, traffic is moving slowly, "
            "and no injuries or property damage are reported. Monitoring "
            "only is requested in case the rain returns."
        ),
        hazard=HazardType.waterlogging,
        location="Market Street, old town",
        source_type=SourceType.news,
        independent_corroborations=1,
        reported_minutes_ago=60,
        location_precise=True,
        conflicting_reports=False,
        requested_action=RequestedAction.monitor_only,
        reporter_severity=Severity.low,
    ),
    "old_screenshot": IncidentReport(
        report_id="sample-old-screenshot",
        title="Recirculated screenshot claims neighbourhood underwater",
        description=(
            _SAMPLE + "A screenshot circulating on social media claims a residential "
            "neighbourhood is underwater. The image carries no date or "
            "location metadata, appears to be days old, and no current "
            "official, news or eyewitness report matches it. The claim is "
            "unverified and needs fresh corroboration before any alert."
        ),
        hazard=HazardType.flood,
        location="Residential neighbourhood, exact area not stated",
        source_type=SourceType.social_media,
        independent_corroborations=0,
        reported_minutes_ago=10_080,  # one week
        location_precise=False,
        conflicting_reports=False,
        requested_action=RequestedAction.public_alert,
        reporter_severity=Severity.moderate,
    ),
}
