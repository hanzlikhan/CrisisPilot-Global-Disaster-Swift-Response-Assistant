"""Live-news corroboration via Serper (Google News) — first-class evidence.

When ``SERPER_API_KEY`` is configured, the verification agent queries Serper's
news endpoint for the reported hazard + location BEFORE the deterministic
rules run. The returned headlines are classified deterministically
(corroborating / conflicting / unrelated) and fed into
:mod:`crisispilot.verification` as independent corroboration evidence:

- Each *distinct, non-social* news domain whose headline/snippet matches the
  hazard and location counts as one independent corroboration (capped at 3,
  combined with report-supplied corroborations, inside the rules).
- A matching headline that contradicts the report (denial / false-alarm /
  "intact" / "all clear" language) flags a conflict -> human review.
- No matching headlines is recorded honestly and changes nothing: absence
  of news is never treated as proof a report is false.
- Any Serper failure (timeout, HTTP error, bad payload) degrades to
  rules-only verification with the failure noted in the audit trail. The
  pipeline never depends on Serper being up.

Search results are evidence, not ground truth: matching is keyword-based
over titles/snippets, so the operator always sees the actual headlines,
sources, dates and links and makes the final call at the human gate.
"""

from __future__ import annotations

import re
import time
from typing import Any
from urllib.parse import urlparse

import httpx

from crisispilot.config import Settings
from crisispilot.schemas import (
    HazardType,
    IncidentReport,
    NewsEvidence,
    NewsItem,
    TriageResult,
)

SERPER_NEWS_URL = "https://google.serper.dev/news"

# Hazard -> keywords that must appear in a headline/snippet for it to count
# as being about the same kind of event.
_HAZARD_KEYWORDS: dict[HazardType, tuple[str, ...]] = {
    HazardType.flood: ("flood", "flooding", "inundat", "river breach", "embankment breach"),
    HazardType.earthquake: ("earthquake", "quake", "tremor", "seismic"),
    HazardType.fire: ("fire", "blaze", "wildfire", "burning"),
    HazardType.storm: ("storm", "cyclone", "hurricane", "typhoon", "tornado"),
    HazardType.landslide: ("landslide", "mudslide", "landslip"),
    HazardType.bridge_collapse: ("bridge collapse", "bridge collapsed", "bridge"),
    HazardType.dam_failure: ("dam", "reservoir"),
    HazardType.waterlogging: ("waterlog", "standing water", "flood"),
    HazardType.other: (),
    HazardType.unknown: (),
}

# Language that contradicts an incident claim. A matching headline with one
# of these phrases is conflicting evidence for a human to reconcile — it is
# never used to declare the original report false automatically.
_CONFLICT_PHRASES = (
    "false alarm",
    "hoax",
    "debunk",
    "denies",
    "denied",
    "no evidence",
    "not true",
    "rumour",
    "rumor",
    "all clear",
    "no damage",
    "no flood",
    "no collapse",
    "bridge intact",
    "dam safe",
    "dam is safe",
    "no casualties",
)

# Social platforms are not independent news corroboration.
_SOCIAL_DOMAINS = (
    "facebook.com",
    "twitter.com",
    "x.com",
    "instagram.com",
    "tiktok.com",
    "youtube.com",
    "reddit.com",
)

_LOCATION_STOPWORDS = {
    "near",
    "exact",
    "area",
    "stated",
    "district",
    "main",
    "over",
    "section",
    "residential",
    "neighbourhood",
    "neighborhood",
    "upstream",
    "downstream",
    "the",
    "and",
    "with",
    "from",
}

_MAX_NEWS_CORROBORATIONS = 3


def build_query(report: IncidentReport, triage: TriageResult) -> str:
    """Build the Serper news query from triage output + report location."""
    hazard = triage.hazard if triage.hazard != HazardType.unknown else report.hazard
    hazard_text = hazard.value.replace("_", " ") if hazard != HazardType.unknown else ""
    location = (report.location or triage.affected_area or "").strip()
    # Keep the query focused: hazard + location, latest news.
    parts = [p for p in (hazard_text, location, "latest news") if p]
    return " ".join(parts).strip()


def _location_tokens(location: str | None) -> set[str]:
    if not location:
        return set()
    tokens = re.findall(r"[a-z0-9]+", location.lower())
    return {t for t in tokens if len(t) >= 4 and t not in _LOCATION_STOPWORDS}


def _domain(link: str) -> str:
    try:
        host = urlparse(link).netloc.lower()
    except ValueError:
        return ""
    return host[4:] if host.startswith("www.") else host


def classify_item(item: NewsItem, report: IncidentReport, triage: TriageResult) -> str:
    """Classify one headline: 'corroborating' | 'conflicting' | 'unrelated'.

    Deterministic keyword matching over title + snippet. A headline counts
    only if it mentions the hazard AND (when the report has a location) at
    least one meaningful location token.
    """
    text = f"{item.title} {item.snippet}".lower()
    hazard = triage.hazard if triage.hazard != HazardType.unknown else report.hazard
    keywords = _HAZARD_KEYWORDS.get(hazard, ())
    if keywords and not any(word in text for word in keywords):
        return "unrelated"
    tokens = _location_tokens(report.location or triage.affected_area)
    if tokens and not any(token in text for token in tokens):
        return "unrelated"
    if any(phrase in text for phrase in _CONFLICT_PHRASES):
        return "conflicting"
    return "corroborating"


def summarise_items(
    query: str, items: list[NewsItem], report: IncidentReport, triage: TriageResult
) -> NewsEvidence:
    """Classify headlines and count independent corroborating/conflicting sources."""
    classified: list[NewsItem] = []
    corroborating_domains: list[str] = []
    conflicting_domains: list[str] = []
    for item in items:
        stance = classify_item(item, report, triage)
        classified.append(item.model_copy(update={"stance": stance}))
        domain = item.domain or _domain(item.link)
        is_social = any(domain == s or domain.endswith("." + s) for s in _SOCIAL_DOMAINS)
        if is_social or not domain:
            continue  # shown to the operator, never counted as independent
        if stance == "corroborating" and domain not in corroborating_domains:
            corroborating_domains.append(domain)
        elif stance == "conflicting" and domain not in conflicting_domains:
            conflicting_domains.append(domain)

    corroborations = min(len(corroborating_domains), _MAX_NEWS_CORROBORATIONS)
    if not classified:
        status = "no_results"
        detail = (
            f"Live news search for '{query}' returned no headlines. "
            "Absence of news coverage is not evidence the report is false; "
            "verification continued on the report's own evidence."
        )
    elif corroborations or conflicting_domains:
        status = "ok"
        detail = (
            f"Live news search for '{query}': {len(classified)} headline(s), "
            f"{corroborations} independent corroborating source(s) "
            f"({', '.join(corroborating_domains[:_MAX_NEWS_CORROBORATIONS]) or 'none'}), "
            f"{len(conflicting_domains)} conflicting source(s)"
            + (f" ({', '.join(conflicting_domains)})" if conflicting_domains else "")
            + "."
        )
    else:
        status = "no_matching_headlines"
        detail = (
            f"Live news search for '{query}' returned {len(classified)} headline(s), "
            "none matching this hazard and location. Absence of matching news "
            "is not evidence the report is false; verification continued on "
            "the report's own evidence."
        )
    return NewsEvidence(
        status=status,
        query=query,
        items=classified,
        independent_corroborating_sources=corroborations,
        corroborating_sources=corroborating_domains[:_MAX_NEWS_CORROBORATIONS],
        conflicting_sources=conflicting_domains,
        detail=detail,
    )


class SerperNewsClient:
    """Serper Google News client. Never raises: failures return evidence
    with ``status='unavailable'`` so verification degrades to rules-only."""

    def __init__(
        self,
        settings: Settings,
        transport: httpx.BaseTransport | None = None,
        sleep: Any = time.sleep,
    ) -> None:
        self.settings = settings
        self._transport = transport
        self._sleep = sleep

    @property
    def configured(self) -> bool:
        return bool(self.settings.serper_api_key)

    def fetch(self, report: IncidentReport, triage: TriageResult) -> NewsEvidence:
        query = build_query(report, triage)
        if not self.configured:
            return NewsEvidence(
                status="not_configured",
                query=query,
                detail=(
                    "Live news verification is off (SERPER_API_KEY not set); "
                    "verification used the report's own evidence only."
                ),
            )

        attempts = max(self.settings.serper_max_retries, 0) + 1
        last_error: Exception | None = None
        for attempt in range(attempts):
            try:
                payload = self._post(query)
                items = self._parse(payload)
                return summarise_items(query, items, report, triage)
            except Exception as exc:  # timeout / HTTP / payload — degrade, never crash
                last_error = exc
                if attempt + 1 < attempts:
                    self._sleep(0.3 * (attempt + 1))
        return NewsEvidence(
            status="unavailable",
            query=query,
            detail=(
                f"Live news search unavailable ({type(last_error).__name__}: "
                f"{last_error}); verification continued rules-only on the "
                "report's own evidence. This does not count against the report."
            ),
        )

    def _post(self, query: str) -> dict:
        with httpx.Client(
            timeout=self.settings.serper_timeout_seconds,
            transport=self._transport,
        ) as client:
            response = client.post(
                SERPER_NEWS_URL,
                headers={
                    "X-API-KEY": self.settings.serper_api_key or "",
                    "Content-Type": "application/json",
                },
                json={
                    "q": query,
                    "num": self.settings.serper_max_results,
                    "hl": "en",
                    # Past week: corroboration must be current coverage.
                    "tbs": "qdr:w",
                },
            )
            response.raise_for_status()
            data = response.json()
        if not isinstance(data, dict):
            raise ValueError("Serper returned a non-object payload")
        return data

    @staticmethod
    def _parse(payload: dict) -> list[NewsItem]:
        raw_items = payload.get("news") or payload.get("organic") or []
        items: list[NewsItem] = []
        for raw in raw_items:
            if not isinstance(raw, dict):
                continue
            title = str(raw.get("title") or "").strip()
            link = str(raw.get("link") or "").strip()
            if not title or not link:
                continue
            items.append(
                NewsItem(
                    title=title,
                    source=str(raw.get("source") or "").strip() or None,
                    domain=_domain(link),
                    date=str(raw.get("date") or "").strip() or None,
                    snippet=str(raw.get("snippet") or "").strip(),
                    link=link,
                )
            )
        return items
