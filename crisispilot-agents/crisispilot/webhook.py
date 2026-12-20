"""Discord webhook alert sender for CrisisPilot.

Live-first posture (see SPEC.md, user correction 20 Dec 2026):
- When ``WEBHOOK_URL`` is configured, approval means a real POST to Discord.
- Dry-run happens ONLY as an explicit opt-in (``webhook_dry_run=True`` in
  settings, or the CLI ``--dry-run`` flag passed through here).
- With no webhook URL configured, nothing is sent and the result says so
  plainly, with setup instructions — it never pretends an alert went out.
- ``send_alert`` never raises into the graph: every failure mode is reported
  back as a :class:`~crisispilot.schemas.DispatchResult`.
- The webhook URL is a secret; it is never logged or echoed in results.
"""

from __future__ import annotations

import logging
import time
from typing import TYPE_CHECKING

import httpx

from crisispilot.schemas import DispatchResult

if TYPE_CHECKING:
    from crisispilot.config import Settings
    from crisispilot.schemas import AlertPayload

logger = logging.getLogger(__name__)

SETUP_DETAIL = (
    "Alert NOT sent: no Discord webhook configured. To enable real alerts, "
    "add WEBHOOK_URL=<your Discord webhook URL> to the .env file in the "
    "project root (Discord: channel settings -> Integrations -> Webhooks "
    "-> New Webhook -> Copy Webhook URL), then restart."
)

# Discord embed colours per severity (decimal RGB).
_SEVERITY_COLOURS: dict[str, int] = {
    "low": 0x2ECC71,  # green
    "moderate": 0xF1C40F,  # yellow
    "high": 0xE67E22,  # orange
    "critical": 0xE74C3C,  # red
}
_DEFAULT_COLOUR = 0x95A5A6  # grey, for any unexpected severity value

# Discord embed size limits.
_MAX_TITLE = 256
_MAX_DESCRIPTION = 4096
_MAX_FIELD_VALUE = 1024


def _enum_value(value: object) -> str:
    """Return the plain string for an enum member or a raw string."""
    return str(getattr(value, "value", value))


def _truncate(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return text[: limit - 1].rstrip() + "…"


class WebhookSender:
    """Sends human-approved alerts to a Discord channel via webhook.

    Parameters mirror the spec defaults: 10s timeout, 2 retries with
    exponential backoff. They are constructor arguments (rather than
    hard-coded) so tests can shrink the backoff.
    """

    def __init__(
        self,
        settings: Settings,
        *,
        dry_run: bool | None = None,
        timeout_seconds: float = 10.0,
        max_retries: int = 2,
        backoff_seconds: float = 0.5,
    ) -> None:
        self._settings = settings
        # Explicit override (e.g. CLI --dry-run) wins over settings; with no
        # override, settings.webhook_dry_run decides (default False = live).
        self._dry_run_override = dry_run
        self._timeout_seconds = timeout_seconds
        self._max_retries = max(0, max_retries)
        self._backoff_seconds = backoff_seconds

    @property
    def dry_run(self) -> bool:
        """True only when dry-run was explicitly opted into."""
        if self._dry_run_override is not None:
            return self._dry_run_override
        return bool(self._settings.webhook_dry_run)

    @property
    def configured(self) -> bool:
        """True when a webhook URL is present (value never exposed)."""
        return bool(self._settings.webhook_url)

    def send_alert(self, payload: AlertPayload) -> DispatchResult:
        """Deliver ``payload`` (or simulate delivery in dry-run mode).

        Never raises: transport errors, timeouts and non-2xx responses are
        all converted into a ``DispatchResult`` with ``sent=False``.
        """
        try:
            if self.dry_run:
                return self._dry_run_result(payload)
            if not self.configured:
                logger.warning(SETUP_DETAIL)
                return DispatchResult(sent=False, dry_run=False, detail=SETUP_DETAIL)
            return self._send_live(payload)
        except Exception as exc:  # last-resort guard: never raise into graph
            logger.exception("Unexpected webhook failure")
            return DispatchResult(
                sent=False,
                dry_run=self.dry_run,
                detail=f"Webhook send failed unexpectedly: {type(exc).__name__}: {exc}",
            )

    # -- internals ---------------------------------------------------------

    def _dry_run_result(self, payload: AlertPayload) -> DispatchResult:
        detail = (
            "Dry-run (explicitly enabled): alert not sent. "
            f"Would POST to Discord: [{_enum_value(payload.severity).upper()}] "
            f"{payload.headline}"
        )
        logger.info(detail)
        return DispatchResult(sent=False, dry_run=True, detail=detail)

    def _send_live(self, payload: AlertPayload) -> DispatchResult:
        url = self._settings.webhook_url
        assert url  # guaranteed by the dry_run check in send_alert
        body = {"embeds": [self._build_embed(payload)]}
        attempts = self._max_retries + 1
        last_detail = "no attempt made"

        for attempt in range(1, attempts + 1):
            try:
                response = httpx.post(url, json=body, timeout=self._timeout_seconds)
            except httpx.HTTPError as exc:
                last_detail = f"transport error: {type(exc).__name__}: {exc}"
                logger.warning("Webhook attempt %d/%d failed: %s", attempt, attempts, last_detail)
            else:
                if 200 <= response.status_code < 300:
                    detail = f"Alert delivered to Discord (HTTP {response.status_code})."
                    logger.info(detail)
                    return DispatchResult(sent=True, dry_run=False, detail=detail)
                last_detail = f"Discord returned HTTP {response.status_code}"
                logger.warning("Webhook attempt %d/%d failed: %s", attempt, attempts, last_detail)
                # Only rate-limit / server errors are worth retrying; a 4xx
                # (bad URL, malformed payload) will not fix itself.
                if response.status_code != 429 and response.status_code < 500:
                    break

            if attempt < attempts:
                time.sleep(self._backoff_seconds * (2 ** (attempt - 1)))

        detail = f"Alert not delivered after {attempt} attempt(s): {last_detail}."
        logger.error(detail)
        return DispatchResult(sent=False, dry_run=False, detail=detail)

    @staticmethod
    def _build_embed(payload: AlertPayload) -> dict:
        severity = _enum_value(payload.severity)
        fields = [
            {"name": "Severity", "value": severity.upper(), "inline": True},
            {
                "name": "Evidence band",
                "value": _enum_value(payload.evidence_band),
                "inline": True,
            },
            {
                "name": "Location",
                "value": _truncate(payload.location or "Not specified", _MAX_FIELD_VALUE),
                "inline": False,
            },
            {
                "name": "Incident thread",
                "value": _truncate(payload.thread_id, _MAX_FIELD_VALUE),
                "inline": False,
            },
        ]
        return {
            "title": _truncate(payload.headline, _MAX_TITLE),
            "description": _truncate(payload.message, _MAX_DESCRIPTION),
            "color": _SEVERITY_COLOURS.get(severity, _DEFAULT_COLOUR),
            "fields": fields,
            "footer": {"text": "CrisisPilot — human-approved alert"},
        }
