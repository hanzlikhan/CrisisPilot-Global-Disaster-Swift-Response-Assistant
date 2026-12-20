"""CrisisPilot command-line interface — live, real-time agent streaming.

Usage:
    python -m crisispilot.cli demo [--scenario NAME|all]
                                   [--auto approve|reject|escalate|proceed]
                                   [--dry-run] [--operator NAME]
    python -m crisispilot.cli run --json '{...}' [--auto ...] [--dry-run]

CrisisPilot runs LIVE only: real Groq LLM calls in every agent, a real
Discord webhook POST after explicit human approval, and agent steps streamed
to the terminal as they happen. There is no offline/demo fallback — if
``GROQ_API_KEY`` is missing, the CLI prints setup instructions and exits
non-zero. The built-in scenarios are fictional SAMPLE REPORTS (input data)
processed by the real agents.

Dry-run (no webhook POST) happens only when explicitly requested with
``--dry-run`` or ``WEBHOOK_DRY_RUN=true`` in ``.env``.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import uuid

try:  # Guarded so `--help` works even before the rest of the package lands.
    from crisispilot.audit import AuditLog
    from crisispilot.config import get_settings
    from crisispilot.graph import build_graph, resume_incident, run_incident
    from crisispilot.scenarios import SCENARIOS
    from crisispilot.schemas import IncidentReport, OperatorDecision
    from crisispilot.webhook import WebhookSender

    try:
        from crisispilot.graph import stream_incident
    except ImportError:  # older graph module without streaming
        stream_incident = None  # type: ignore[assignment]

    _IMPORT_ERROR: Exception | None = None
except Exception as exc:  # pragma: no cover - exercised only in partial trees
    _IMPORT_ERROR = exc
    SCENARIOS = {}  # type: ignore[assignment]

_FALLBACK_SCENARIO_NAMES = [
    "verified_flood",
    "conflicting_bridge",
    "viral_rumor",
    "resource_allocation",
    "low_waterlogging",
    "old_screenshot",
]

SETUP_INSTRUCTIONS = """\
CrisisPilot runs live only — GROQ_API_KEY is not configured, so no agents
were started and nothing was faked.

To connect it (about 2 minutes):
  1. Copy .env.example to .env in the project root
     (~/workspace/crisispilot-presentable/crisispilot-agents/.env)
  2. Get a free Groq API key at https://console.groq.com/keys
  3. Put it in .env:   GROQ_API_KEY=<your key>
  4. For real Discord alerts after you approve, also add:
                       WEBHOOK_URL=<your Discord webhook URL>
     (Discord: channel settings -> Integrations -> Webhooks -> New Webhook)
  5. Optional, for live-news corroboration during verification:
                       SERPER_API_KEY=<your key from https://serper.dev>
  6. Re-run the same command.
"""


def _now() -> str:
    return time.strftime("%H:%M:%S")


def _print(message: str = "") -> None:
    print(message, flush=True)


def _value(raw: object) -> str:
    return str(getattr(raw, "value", raw))


# ---------------------------------------------------------------------------
# Streaming event rendering
# ---------------------------------------------------------------------------


class _StreamRenderer:
    """Merges streamed node updates into state and prints them as they land.

    Accepts the raw LangGraph ``stream_mode="updates"`` shape
    (``{node_name: state_update}``, interrupt under ``"__interrupt__"``) as
    well as normalised event dicts (``{"node": ..., "update"/"state": ...}``
    or ``{"event": "node_started"|"node_finished", ...}``), so the CLI keeps
    working whichever shape ``graph.stream_incident`` yields.
    """

    def __init__(self) -> None:
        self.state: dict = {}
        self._seen_audit: set[tuple] = set()
        self._printed_audit: set[tuple] = set()

    def consume(self, event: object) -> None:
        if isinstance(event, tuple) and len(event) == 2:
            event = event[1]  # (stream_mode, chunk) pairs
        if not isinstance(event, dict):
            _print(f"[{_now()}] {event}")
            return
        if "node" in event or "event" in event:
            self._consume_event_dict(event)
            return
        for node, update in event.items():
            if node == "__interrupt__":
                self.state["__interrupt__"] = update
                continue
            self._apply(node, update if isinstance(update, dict) else {})

    def _consume_event_dict(self, event: dict) -> None:
        node = str(event.get("node") or event.get("name") or "agent")
        kind = str(event.get("event") or event.get("type") or "")
        if kind in ("node_started", "started", "start"):
            _print(f"[{_now()}] -> {node} started ...")
            return
        update = event.get("update") or event.get("state") or event.get("output") or {}
        if isinstance(update, dict) and "__interrupt__" in update:
            self.state["__interrupt__"] = update["__interrupt__"]
            update = {k: v for k, v in update.items() if k != "__interrupt__"}
        self._apply(node, update if isinstance(update, dict) else {})

    def _apply(self, node: str, update: dict) -> None:
        for key, val in update.items():
            if key == "audit" and isinstance(val, list):
                existing = self.state.setdefault("audit", [])
                for entry in val:
                    marker = self._audit_marker(entry)
                    if marker not in self._seen_audit:
                        self._seen_audit.add(marker)
                        existing.append(entry)
            else:
                self.state[key] = val
        _print(f"[{_now()}] OK {node} finished")
        self._summarise(node, update)

    @staticmethod
    def _audit_marker(entry: object) -> tuple:
        if isinstance(entry, dict):
            return (
                str(entry.get("timestamp")),
                str(entry.get("actor")),
                str(entry.get("action")),
                str(entry.get("detail")),
            )
        return (str(entry),)

    def _summarise(self, node: str, update: dict) -> None:
        triage = update.get("triage")
        if isinstance(triage, dict):
            _print(
                f"    triage: hazard={_value(triage.get('hazard'))} "
                f"severity={_value(triage.get('severity'))}"
            )
            if triage.get("summary"):
                _print(f"    summary: {triage['summary']}")
            for risk in triage.get("immediate_risks") or []:
                _print(f"    risk: {risk}")
            if triage.get("reasoning"):
                _print(f"    reasoning: {triage['reasoning']}")

        verification = update.get("verification")
        if isinstance(verification, dict):
            score = verification.get("evidence_score")
            score_text = f"{score:.2f}" if isinstance(score, (int, float)) else str(score)
            _print(
                f"    verification: band={_value(verification.get('band'))} "
                f"score={score_text} (heuristic) "
                f"route={_value(verification.get('route'))} "
                f"conflict={verification.get('conflict_detected')}"
            )
            for check in verification.get("checks") or []:
                if isinstance(check, dict):
                    mark = "pass" if check.get("passed") else "FAIL"
                    _print(f"      [{mark}] {check.get('name')}: {check.get('detail')}")
            news = verification.get("news")
            if isinstance(news, dict):
                _print(
                    f"    live news: status={news.get('status')} "
                    f"query={news.get('query')!r} "
                    f"independent_corroborating="
                    f"{news.get('independent_corroborating_sources')}"
                )
                for item in news.get("items") or []:
                    if isinstance(item, dict):
                        _print(
                            f"      [{item.get('stance')}] {item.get('title')} "
                            f"({item.get('source') or item.get('domain')}"
                            + (f", {item.get('date')}" if item.get("date") else "")
                            + f") {item.get('link')}"
                        )
            if verification.get("reasoning"):
                _print(f"    reasoning: {verification['reasoning']}")
            for item in verification.get("what_would_change") or []:
                _print(f"    would change with: {item}")

        plan = update.get("plan")
        if isinstance(plan, dict):
            _print(f"    plan: {_value(plan.get('recommended_action'))}")
            if plan.get("alert_headline"):
                _print(f"    headline: {plan['alert_headline']}")
            if plan.get("alert_message"):
                _print(f"    message: {plan['alert_message']}")
            for item in plan.get("resource_recommendations") or []:
                _print(f"    resource: {item}")
            for item in plan.get("safety_guidance") or []:
                _print(f"    safety: {item}")
            if plan.get("reasoning"):
                _print(f"    reasoning: {plan['reasoning']}")

        dispatch = update.get("dispatch")
        if isinstance(dispatch, dict):
            _print(
                f"    dispatch: sent={dispatch.get('sent')} "
                f"dry_run={dispatch.get('dry_run')} — {dispatch.get('detail')}"
            )

        if update.get("status"):
            _print(f"    status: {update['status']}")
        for entry in update.get("audit") or []:
            if isinstance(entry, dict):
                marker = self._audit_marker(entry)
                if marker in self._printed_audit:
                    continue
                self._printed_audit.add(marker)
                _print(
                    f"    audit: {entry.get('actor')} / {entry.get('action')} "
                    f"— {entry.get('detail')}"
                )


def _interrupt_payload(state: dict) -> dict | None:
    raw = state.get("__interrupt__")
    if not raw:
        return None
    first = raw[0] if isinstance(raw, (list, tuple)) else raw
    payload = getattr(first, "value", first)
    if isinstance(payload, dict) and "value" in payload and isinstance(payload["value"], dict):
        payload = payload["value"]
    return payload if isinstance(payload, dict) else {"summary": str(payload)}


# ---------------------------------------------------------------------------
# Operator interaction
# ---------------------------------------------------------------------------


def _ask_operator(payload: dict, auto: str | None, operator: str) -> OperatorDecision:
    stage = payload.get("stage", "approval")
    allowed = [str(a) for a in (payload.get("allowed_actions") or [])] or (
        ["proceed", "reject", "hold"] if stage == "review" else ["approve", "reject", "escalate"]
    )
    _print()
    _print(f"[{_now()}] === HUMAN DECISION REQUIRED ({stage}) ===")
    headline = payload.get("headline") or payload.get("summary")
    if headline:
        _print(f"    {headline}")
    if payload.get("summary") and payload.get("headline"):
        _print(f"    {payload['summary']}")
    if payload.get("severity") is not None:
        _print(f"    severity: {_value(payload['severity'])}")
    if payload.get("evidence_band") is not None:
        _print(f"    evidence band: {_value(payload['evidence_band'])}")
    plan = payload.get("plan")
    if isinstance(plan, dict):
        if plan.get("alert_headline"):
            _print(f"    proposed alert: {plan['alert_headline']}")
        if plan.get("alert_message"):
            _print(f"    {plan['alert_message']}")
    _print(f"    allowed actions: {', '.join(allowed)}")
    _print("    No alert is sent unless you approve.")

    if auto:
        action = auto
        # Map across stages so --auto approve works at a review gate and
        # --auto proceed works at an approval gate.
        if action not in allowed:
            mapped = {"approve": "proceed", "proceed": "approve"}.get(action)
            if mapped and mapped in allowed:
                _print(f"    --auto {auto} -> {mapped} at this {stage} gate")
                action = mapped
        if action not in allowed:
            action = allowed[0]
            _print(f"    --auto {auto} not allowed here; using {action}")
        _print(f"[{_now()}] operator ({operator}) decision via --auto: {action}")
        return OperatorDecision(action=action, operator=operator)

    while True:
        try:
            answer = input(f"Your decision [{'/'.join(allowed)}]: ").strip().lower()
        except EOFError:
            raise KeyboardInterrupt from None
        if answer in allowed:
            break
        _print(f"    Please type one of: {', '.join(allowed)}")
    try:
        note = input("Note (optional, Enter to skip): ").strip() or None
    except EOFError:
        note = None
    return OperatorDecision(action=answer, operator=operator, note=note)


# ---------------------------------------------------------------------------
# Running one incident, streaming throughout
# ---------------------------------------------------------------------------


def _stream_into(renderer: _StreamRenderer, events) -> None:
    for event in events:
        renderer.consume(event)


def _run_one(graph, audit: AuditLog, report, thread_id: str, auto, operator) -> dict:
    _print(f"[{_now()}] report: {report.title}")
    _print(f"    location: {report.location or 'not stated'}")
    _print(f"    source: {_value(report.source_type)} | thread: {thread_id}")

    renderer = _StreamRenderer()
    if stream_incident is not None:
        _stream_into(renderer, stream_incident(graph, report, thread_id))
    else:  # graph module without streaming: still live, just not streamed
        renderer.consume({"incident": dict(run_incident(graph, report, thread_id))})

    while True:
        payload = _interrupt_payload(renderer.state)
        if payload is None:
            break
        decision = _ask_operator(payload, auto, operator)
        renderer.state.pop("__interrupt__", None)
        _print(f"[{_now()}] resuming with decision: {_value(decision.action)} ...")
        resume_stream = None
        from crisispilot import graph as graph_module

        for name in ("stream_resume_incident", "resume_stream_incident", "stream_resume"):
            resume_stream = getattr(graph_module, name, None)
            if resume_stream is not None:
                break
        if resume_stream is not None:
            _stream_into(renderer, resume_stream(graph, thread_id, decision))
        else:
            resumed = resume_incident(graph, thread_id, decision)
            # Replay only what changed through the renderer so dispatch /
            # final status print in the same format without repeats.
            changed = {key: val for key, val in resumed.items() if renderer.state.get(key) != val}
            renderer.consume({"resume": changed})

    state = renderer.state
    _print()
    _print(f"[{_now()}] final status: {state.get('status', 'completed')}")
    dispatch = state.get("dispatch")
    if isinstance(dispatch, dict):
        _print(
            f"    dispatch: sent={dispatch.get('sent')} "
            f"dry_run={dispatch.get('dry_run')} — {dispatch.get('detail')}"
        )
    entries = audit.read_all(thread_id) or state.get("audit") or []
    if entries:
        _print("    audit trail:")
        for entry in entries:
            if isinstance(entry, dict):
                _print(
                    f"      {entry.get('timestamp', '')} {entry.get('actor')} / "
                    f"{entry.get('action')} — {entry.get('detail')}"
                )
    return state


def _build_runtime(dry_run_flag: bool):
    """Return (settings, graph, audit) or raise SystemExit-ready errors."""
    settings = get_settings()
    if not settings.groq_api_key:
        print(SETUP_INSTRUCTIONS, file=sys.stderr)
        raise SystemExit(2)
    audit = AuditLog(settings.audit_log_path)
    webhook = WebhookSender(settings, dry_run=True if dry_run_flag else None)
    try:
        graph = build_graph(settings, webhook=webhook, audit=audit)
    except Exception as exc:
        if type(exc).__name__ == "SetupError":
            print(f"{exc}\n\n{SETUP_INSTRUCTIONS}", file=sys.stderr)
            raise SystemExit(2) from None
        raise
    return settings, graph, audit, webhook


def _banner(settings, webhook) -> None:
    if webhook.dry_run:
        webhook_label = "DRY-RUN (explicitly enabled — no POST will be sent)"
    elif webhook.configured:
        webhook_label = "LIVE (real Discord POST after your approval)"
    else:
        webhook_label = (
            "NOT CONFIGURED (set WEBHOOK_URL in .env; approved alerts "
            "cannot be delivered until then)"
        )
    _print("CrisisPilot — live multi-agent disaster response")
    _print(f"  LLM: LIVE Groq ({settings.groq_model})")
    _print(f"  Webhook: {webhook_label}")
    if getattr(settings, "serper_api_key", None):
        _print("  Live news: LIVE Serper (headlines corroborate during verification)")
    else:
        _print(
            "  Live news: NOT CONFIGURED (set SERPER_API_KEY in .env for "
            "live headline corroboration; verification is rules-only)"
        )
    _print("  Flow: collect -> verify -> plan -> HUMAN decides -> alert")
    _print()


# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------


def _cmd_demo(args: argparse.Namespace) -> int:
    settings, graph, audit, webhook = _build_runtime(args.dry_run)
    _banner(settings, webhook)
    names = list(SCENARIOS) if args.scenario == "all" else [args.scenario]
    results: dict[str, str] = {}
    failures = 0
    for name in names:
        report = SCENARIOS[name]
        _print(f"=== sample report: {name} (fictional input, real agents) ===")
        thread_id = f"{name}-{uuid.uuid4().hex[:8]}"
        try:
            state = _run_one(graph, audit, report, thread_id, args.auto, args.operator)
            results[name] = str(state.get("status", "completed"))
        except KeyboardInterrupt:
            _print("\nAborted by operator. No further action taken.")
            return 130
        except Exception as exc:
            failures += 1
            results[name] = f"error: {type(exc).__name__}: {exc}"
            print(f"[{_now()}] ERROR in {name}: {exc}", file=sys.stderr, flush=True)
        _print()
    if len(names) > 1:
        _print("=== summary ===")
        for name, status in results.items():
            _print(f"  {name}: {status}")
    return 1 if failures else 0


def _cmd_run(args: argparse.Namespace) -> int:
    try:
        data = json.loads(args.json)
    except json.JSONDecodeError as exc:
        print(f"Invalid --json: {exc}", file=sys.stderr)
        return 2
    if _IMPORT_ERROR is not None:
        print(f"CrisisPilot package is incomplete: {_IMPORT_ERROR}", file=sys.stderr)
        return 2
    try:
        report = IncidentReport.model_validate(data)
    except Exception as exc:
        print(f"Report does not match IncidentReport schema:\n{exc}", file=sys.stderr)
        return 2
    settings, graph, audit, webhook = _build_runtime(args.dry_run)
    _banner(settings, webhook)
    thread_id = f"run-{uuid.uuid4().hex[:8]}"
    try:
        _run_one(graph, audit, report, thread_id, args.auto, args.operator)
    except KeyboardInterrupt:
        _print("\nAborted by operator. No further action taken.")
        return 130
    except Exception as exc:
        print(f"[{_now()}] ERROR: {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
        return 1
    return 0


def build_parser() -> argparse.ArgumentParser:
    scenario_names = list(SCENARIOS) or _FALLBACK_SCENARIO_NAMES
    parser = argparse.ArgumentParser(
        prog="crisispilot",
        description=(
            "CrisisPilot live CLI: real Groq agents stream in real time, "
            "a human decides, then the alert is posted. Requires "
            "GROQ_API_KEY in .env (see .env.example)."
        ),
    )
    sub = parser.add_subparsers(dest="command", required=True)

    demo = sub.add_parser(
        "demo", help="Run fictional sample reports through the real agents, streamed live"
    )
    demo.add_argument(
        "--scenario",
        choices=[*scenario_names, "all"],
        default="verified_flood",
        help="Sample report to run (default: verified_flood; 'all' runs every sample)",
    )
    demo.add_argument(
        "--auto",
        choices=["approve", "reject", "escalate", "proceed"],
        default=None,
        help="Answer every human gate automatically instead of prompting",
    )
    demo.add_argument(
        "--dry-run",
        action="store_true",
        help="Explicitly disable the real webhook POST (alert is logged, not sent)",
    )
    demo.add_argument("--operator", default="operator", help="Operator name for the audit log")
    demo.set_defaults(func=_cmd_demo)

    run = sub.add_parser("run", help="Run one custom incident report given as JSON")
    run.add_argument("--json", required=True, help="IncidentReport as a JSON object string")
    run.add_argument(
        "--auto",
        choices=["approve", "reject", "escalate", "proceed"],
        default=None,
        help="Answer every human gate automatically instead of prompting",
    )
    run.add_argument(
        "--dry-run",
        action="store_true",
        help="Explicitly disable the real webhook POST (alert is logged, not sent)",
    )
    run.add_argument("--operator", default="operator", help="Operator name for the audit log")
    run.set_defaults(func=_cmd_run)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if _IMPORT_ERROR is not None and args.command == "demo":
        print(f"CrisisPilot package is incomplete: {_IMPORT_ERROR}", file=sys.stderr)
        return 2
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
