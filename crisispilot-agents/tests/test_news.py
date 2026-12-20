"""Live-news (Serper) verification tests.

Serper HTTP is mocked with httpx.MockTransport — a TEST DOUBLE for the
network only. Product code always calls the real Serper news endpoint when
SERPER_API_KEY is set, and degrades honestly when it is not.
"""

from __future__ import annotations

import httpx
import pytest
from fastapi.testclient import TestClient

from crisispilot.api import create_app
from crisispilot.config import Settings
from crisispilot.news import SerperNewsClient, build_query
from crisispilot.schemas import (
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
    fields = {
        "title": "Flooding in Faisalabad",
        "description": "Water entered homes after heavy rain.",
        "hazard": HazardType.flood,
        "location": "Faisalabad",
        "source_type": SourceType.social_media,
        "independent_corroborations": 0,
        "reported_minutes_ago": 30,
        "location_precise": True,
        "conflicting_reports": False,
        "requested_action": RequestedAction.public_alert,
        "reporter_severity": Severity.high,
    }
    fields.update(overrides)
    return IncidentReport(**fields)


def make_triage(**overrides) -> TriageResult:
    fields = {
        "hazard": HazardType.flood,
        "severity": Severity.high,
        "summary": "Flood reported at Faisalabad.",
        "affected_area": "Faisalabad",
        "immediate_risks": ["harm to people"],
        "reasoning": "test",
    }
    fields.update(overrides)
    return TriageResult(**fields)


def settings_with_key(**overrides) -> Settings:
    fields = {
        "groq_api_key": "test-double-not-a-real-key",
        "webhook_dry_run": True,
        "serper_api_key": "test-double-serper-key",
        "serper_max_retries": 1,
    }
    fields.update(overrides)
    return Settings(**fields)


def client_returning(payload: dict, captured: dict | None = None) -> SerperNewsClient:
    def handler(request: httpx.Request) -> httpx.Response:
        if captured is not None:
            captured["url"] = str(request.url)
            captured["api_key_header"] = request.headers.get("x-api-key")
            captured["body"] = request.content.decode()
        return httpx.Response(200, json=payload)

    return SerperNewsClient(
        settings_with_key(), transport=httpx.MockTransport(handler), sleep=lambda _: None
    )


CORROBORATING = {
    "news": [
        {
            "title": "Faisalabad flood: rescue teams deployed after heavy rain",
            "link": "https://www.dawn.com/news/123",
            "snippet": "Flood water entered homes in Faisalabad on Sunday.",
            "date": "2 hours ago",
            "source": "Dawn",
        },
        {
            "title": "Flood situation worsens in Faisalabad, officials confirm",
            "link": "https://tribune.com.pk/story/456",
            "snippet": "Authorities confirmed flooding across Faisalabad districts.",
            "date": "3 hours ago",
            "source": "Express Tribune",
        },
        {
            "title": "Faisalabad flooding video goes viral",
            "link": "https://www.facebook.com/watch/789",
            "snippet": "Flood in Faisalabad.",
            "date": "1 hour ago",
            "source": "Facebook",
        },
        {
            "title": "Karachi flood warning issued",
            "link": "https://www.geo.tv/latest/111",
            "snippet": "Flood warning for Karachi.",
            "date": "4 hours ago",
            "source": "Geo News",
        },
    ]
}


def test_query_built_from_hazard_and_location():
    query = build_query(make_report(), make_triage())
    assert "flood" in query and "Faisalabad" in query


def test_corroborating_headlines_count_independent_domains_only():
    captured: dict = {}
    news = client_returning(CORROBORATING, captured).fetch(make_report(), make_triage())
    assert captured["url"] == "https://google.serper.dev/news"
    assert captured["api_key_header"] == "test-double-serper-key"
    assert news.status == "ok"
    # Dawn + Tribune count; Facebook (social) and Karachi (wrong location) do not.
    assert news.independent_corroborating_sources == 2
    assert set(news.corroborating_sources) == {"dawn.com", "tribune.com.pk"}
    stances = {item.domain: item.stance for item in news.items}
    assert stances["dawn.com"] == "corroborating"
    assert stances["geo.tv"] == "unrelated"
    # Headlines are visible evidence: title, source, date, link preserved.
    dawn = next(i for i in news.items if i.domain == "dawn.com")
    assert dawn.source == "Dawn" and dawn.date == "2 hours ago" and dawn.link


def test_social_report_plus_news_corroboration_can_reach_gate():
    news = client_returning(CORROBORATING).fetch(make_report(), make_triage())
    result = assess_evidence(make_report(), make_triage(), news=news)
    assert result.news_corroborations == 2
    assert result.total_corroborations == 2
    # social 0.12 + 2*0.10 + fresh 0.15 + precise 0.10 = 0.57 -> moderate
    assert result.route == Route.plan_and_gate
    assert result.news is not None and result.news.items


def test_social_report_without_news_still_cannot_reach_gate():
    result = assess_evidence(make_report(), make_triage(), news=None)
    assert result.route == Route.hold


def test_no_results_is_not_evidence_against_report():
    news = client_returning({"news": []}).fetch(make_report(), make_triage())
    assert news.status == "no_results"
    assert news.independent_corroborating_sources == 0
    assert "not evidence the report is false" in news.detail
    result = assess_evidence(make_report(), make_triage(), news=news)
    assert result.route == Route.hold  # unchanged: still unverified, never "false"
    assert "false" not in result.reasoning.lower()


def test_conflicting_headlines_force_human_review():
    payload = {
        "news": [
            {
                "title": "Officials deny Faisalabad flood reports, call it a false alarm",
                "link": "https://www.dawn.com/news/999",
                "snippet": "Authorities denied flooding in Faisalabad.",
                "date": "1 hour ago",
                "source": "Dawn",
            }
        ]
    }
    news = client_returning(payload).fetch(make_report(), make_triage())
    assert news.conflicting_sources == ["dawn.com"]
    official = make_report(source_type=SourceType.official, independent_corroborations=3)
    result = assess_evidence(official, make_triage(), news=news)
    assert result.conflict_detected is True
    assert result.route == Route.human_review


def test_api_error_degrades_to_rules_only():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, json={"error": "boom"})

    client = SerperNewsClient(
        settings_with_key(), transport=httpx.MockTransport(handler), sleep=lambda _: None
    )
    news = client.fetch(make_report(), make_triage())
    assert news.status == "unavailable"
    assert news.independent_corroborating_sources == 0
    official = make_report(source_type=SourceType.official, independent_corroborations=3)
    result = assess_evidence(official, make_triage(), news=news)
    assert result.route == Route.plan_and_gate  # Serper down never blocks the pipeline


def test_timeout_degrades_to_rules_only():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("timed out", request=request)

    client = SerperNewsClient(
        settings_with_key(), transport=httpx.MockTransport(handler), sleep=lambda _: None
    )
    news = client.fetch(make_report(), make_triage())
    assert news.status == "unavailable"
    assert "does not count against the report" in news.detail


def test_no_key_path_is_honest_not_configured():
    client = SerperNewsClient(settings_with_key(serper_api_key=None))
    news = client.fetch(make_report(), make_triage())
    assert news.status == "not_configured"
    assert news.items == []


def test_retry_recovers_from_transient_failure():
    calls = {"count": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["count"] += 1
        if calls["count"] == 1:
            return httpx.Response(503, json={})
        return httpx.Response(200, json=CORROBORATING)

    client = SerperNewsClient(
        settings_with_key(), transport=httpx.MockTransport(handler), sleep=lambda _: None
    )
    news = client.fetch(make_report(), make_triage())
    assert news.status == "ok"
    assert calls["count"] == 2


def test_health_reports_serper_configured():
    app = create_app(settings=settings_with_key())
    body = TestClient(app).get("/health").json()
    assert body["serper_configured"] is True
    app = create_app(settings=settings_with_key(serper_api_key=None))
    body = TestClient(app).get("/health").json()
    assert body["serper_configured"] is False


@pytest.mark.parametrize("status", ["no_results", "unavailable", "not_configured"])
def test_news_absence_never_declares_false(status):
    from crisispilot.schemas import NewsEvidence

    news = NewsEvidence(status=status, query="flood Faisalabad", detail="x")
    result = assess_evidence(make_report(), make_triage(), news=news)
    assert "false" not in result.reasoning.lower()
    assert result.news_corroborations == 0


def test_graph_verification_fetches_live_news_into_state(settings, audit_log, fake_llm):
    """Wiring proof: the verification node calls the news client and the
    headlines land in checkpointed state + audit for the operator."""
    from crisispilot.graph import build_graph, run_incident
    from crisispilot.schemas import NewsEvidence, NewsItem

    class StubNewsClient:
        def fetch(self, report, triage):
            return NewsEvidence(
                status="ok",
                query="flood Faisalabad latest news",
                items=[
                    NewsItem(
                        title="Faisalabad flood: rescue teams deployed",
                        source="Dawn",
                        domain="dawn.com",
                        date="2 hours ago",
                        snippet="Flood water entered homes in Faisalabad.",
                        link="https://www.dawn.com/news/123",
                        stance="corroborating",
                    )
                ],
                independent_corroborating_sources=1,
                corroborating_sources=["dawn.com"],
                detail="1 independent corroborating source (dawn.com).",
            )

    graph = build_graph(settings, llm=fake_llm, audit=audit_log, news_client=StubNewsClient())
    report = make_report(source_type=SourceType.official, independent_corroborations=2)
    state = run_incident(graph, report, "news-wiring-test")
    verification = state["verification"]
    assert verification["news"]["status"] == "ok"
    assert verification["news"]["items"][0]["source"] == "Dawn"
    assert verification["news_corroborations"] == 1
    audit_actions = [e["action"] for e in state["audit"]]
    assert "live_news_search" in audit_actions
