"""CrisisPilot HTTP API — live agents, human gate, SSE streaming.

Endpoints:
    GET  /health                              live config status (no secrets)
    POST /incidents                           start an incident (pauses at gate)
    POST /incidents/stream                    same, streamed as SSE node events
    POST /incidents/{thread_id}/decision      operator decision, resumes graph
    POST /incidents/{thread_id}/decision/stream   decision, streamed as SSE
    GET  /incidents/{thread_id}               current state + audit trail

Live-first: incidents run real Groq agents. Without ``GROQ_API_KEY`` the
incident endpoints return 503 with exact setup instructions — there is no
offline fallback. The CLI (``python -m crisispilot.cli demo``) is the other
streaming surface.

This API has no authentication and keeps state in memory; it is a local
demo/operator surface, not a public emergency service. Do not expose it to
the internet as-is.
"""

from __future__ import annotations

import json
import threading
import uuid
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum

from fastapi import FastAPI, HTTPException
from fastapi.responses import StreamingResponse

try:  # Guarded so the app still constructs (and /health answers) in a
    # partial tree; incident endpoints then return a clear 503.
    from crisispilot.audit import AuditLog
    from crisispilot.config import get_settings
    from crisispilot.graph import build_graph, resume_incident, run_incident
    from crisispilot.schemas import IncidentReport, OperatorDecision
    from crisispilot.webhook import WebhookSender

    try:
        from crisispilot.graph import stream_incident
    except ImportError:
        stream_incident = None  # type: ignore[assignment]

    _IMPORT_ERROR: Exception | None = None
except Exception as exc:  # pragma: no cover - partial tree only
    _IMPORT_ERROR = exc
    IncidentReport = dict  # type: ignore[assignment,misc]
    OperatorDecision = dict  # type: ignore[assignment,misc]

SETUP_DETAIL = (
    "GROQ_API_KEY is not configured, so no agents were started. Add "
    "GROQ_API_KEY=<your key from https://console.groq.com/keys> to the .env "
    "file in the project root (copy .env.example first), optionally add "
    "WEBHOOK_URL=<Discord webhook URL> for real alerts, then restart the API."
)


@dataclass
class _Runtime:
    settings: object | None = None
    graph: object | None = None
    audit: object | None = None
    webhook: object | None = None
    graph_injected: bool = False
    states: dict[str, dict] = field(default_factory=dict)
    lock: threading.Lock = field(default_factory=threading.Lock)


def _jsonable(value: object) -> object:
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, datetime):
        return value.isoformat()
    if hasattr(value, "model_dump"):
        return _jsonable(value.model_dump(mode="json"))  # type: ignore[union-attr]
    if hasattr(value, "value"):  # LangGraph Interrupt and friends
        return _jsonable(value.value)  # type: ignore[union-attr]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)


def _interrupt_payload(state: dict) -> dict | None:
    raw = state.get("__interrupt__")
    if not raw:
        return None
    first = raw[0] if isinstance(raw, (list, tuple)) else raw
    payload = _jsonable(first)
    if isinstance(payload, dict) and isinstance(payload.get("value"), dict):
        payload = payload["value"]
    return payload if isinstance(payload, dict) else {"summary": str(payload)}


def _summary(thread_id: str, state: dict) -> dict:
    interrupt = _interrupt_payload(state)
    status = state.get("status") or ("awaiting_operator" if interrupt else "completed")
    return {
        "thread_id": thread_id,
        "status": status,
        "interrupt": interrupt,
        "triage": _jsonable(state.get("triage")),
        "verification": _jsonable(state.get("verification")),
        "plan": _jsonable(state.get("plan")),
        "dispatch": _jsonable(state.get("dispatch")),
    }


def create_app(settings=None, graph=None, audit=None, webhook=None) -> FastAPI:
    """Build the FastAPI app. Dependencies are injectable for tests; by
    default the runtime (settings + graph) is built lazily on first use so
    importing this module never requires keys."""
    runtime = _Runtime(
        settings=settings,
        graph=graph,
        audit=audit,
        webhook=webhook,
        graph_injected=graph is not None,
    )
    app = FastAPI(
        title="CrisisPilot",
        version="1.0.0",
        description=(
            "Live multi-agent disaster response: agents collect, verify and "
            "plan; a human decides; only then is an alert dispatched."
        ),
    )
    app.state.runtime = runtime

    def ensure_settings():
        if _IMPORT_ERROR is not None:
            raise HTTPException(
                status_code=503,
                detail=f"CrisisPilot package is incomplete: {_IMPORT_ERROR}",
            )
        if runtime.settings is None:
            runtime.settings = get_settings()
        return runtime.settings

    def ensure_runtime() -> _Runtime:
        settings_obj = ensure_settings()
        if runtime.graph is None:
            if not getattr(settings_obj, "groq_api_key", None):
                raise HTTPException(status_code=503, detail=SETUP_DETAIL)
            if runtime.audit is None:
                runtime.audit = AuditLog(settings_obj.audit_log_path)
            if runtime.webhook is None:
                runtime.webhook = WebhookSender(settings_obj)
            try:
                runtime.graph = build_graph(
                    settings_obj, webhook=runtime.webhook, audit=runtime.audit
                )
            except Exception as exc:
                if type(exc).__name__ == "SetupError":
                    raise HTTPException(status_code=503, detail=f"{exc} {SETUP_DETAIL}") from None
                raise
        elif runtime.audit is None and hasattr(settings_obj, "audit_log_path"):
            runtime.audit = AuditLog(settings_obj.audit_log_path)
        return runtime

    # -- health ------------------------------------------------------------

    @app.get("/health")
    def health() -> dict:
        if _IMPORT_ERROR is not None:
            return {
                "status": "degraded",
                "ready": False,
                "mode": "live",
                "groq_configured": False,
                "webhook_configured": False,
                "serper_configured": False,
                "dry_run": False,
                "detail": f"CrisisPilot package is incomplete: {_IMPORT_ERROR}",
            }
        settings_obj = ensure_settings()
        groq_configured = bool(getattr(settings_obj, "groq_api_key", None))
        webhook_configured = bool(getattr(settings_obj, "webhook_url", None))
        serper_configured = bool(getattr(settings_obj, "serper_api_key", None))
        dry_run = bool(getattr(settings_obj, "webhook_dry_run", False))
        return {
            "status": "ok",
            "ready": groq_configured or runtime.graph_injected,
            "mode": "live",
            "groq_configured": groq_configured,
            "groq_model": getattr(settings_obj, "groq_model", None),
            "webhook_configured": webhook_configured,
            "serper_configured": serper_configured,
            "dry_run": dry_run,
            "webhook_dry_run": dry_run,
            "detail": None if groq_configured else SETUP_DETAIL,
        }

    # -- incidents ----------------------------------------------------------

    @app.post("/incidents")
    def create_incident(report: IncidentReport) -> dict:
        rt = ensure_runtime()
        thread_id = uuid.uuid4().hex
        with rt.lock:
            try:
                state = dict(run_incident(rt.graph, report, thread_id))
            except Exception as exc:
                raise HTTPException(
                    status_code=500,
                    detail=f"Incident run failed: {type(exc).__name__}: {exc}",
                ) from None
            rt.states[thread_id] = state
        return _summary(thread_id, state)

    @app.post("/incidents/stream")
    def create_incident_stream(report: IncidentReport) -> StreamingResponse:
        rt = ensure_runtime()
        thread_id = uuid.uuid4().hex

        def events() -> Iterator[str]:
            yield _sse("started", {"thread_id": thread_id})
            state: dict = {}
            with rt.lock:
                try:
                    if stream_incident is not None:
                        for event in stream_incident(rt.graph, report, thread_id):
                            _merge_event(state, event)
                            yield _sse("node", _jsonable(event))
                    else:
                        state = dict(run_incident(rt.graph, report, thread_id))
                        yield _sse("node", _jsonable(state))
                except Exception as exc:
                    yield _sse(
                        "error",
                        {"detail": f"{type(exc).__name__}: {exc}", "thread_id": thread_id},
                    )
                    return
                rt.states[thread_id] = state
            yield _sse("final", _summary(thread_id, state))

        return StreamingResponse(events(), media_type="text/event-stream")

    @app.post("/incidents/{thread_id}/decision")
    def decide(thread_id: str, decision: OperatorDecision) -> dict:
        rt = ensure_runtime()
        _require_pending(rt, thread_id)
        with rt.lock:
            try:
                state = dict(resume_incident(rt.graph, thread_id, decision))
            except Exception as exc:
                raise HTTPException(
                    status_code=500,
                    detail=f"Resume failed: {type(exc).__name__}: {exc}",
                ) from None
            rt.states[thread_id] = state
        return _summary(thread_id, state)

    @app.post("/incidents/{thread_id}/decision/stream")
    def decide_stream(thread_id: str, decision: OperatorDecision) -> StreamingResponse:
        rt = ensure_runtime()
        _require_pending(rt, thread_id)

        def events() -> Iterator[str]:
            yield _sse("started", {"thread_id": thread_id})
            state: dict = dict(rt.states.get(thread_id) or {})
            state.pop("__interrupt__", None)
            with rt.lock:
                try:
                    resume_stream = _resume_stream_fn()
                    if resume_stream is not None:
                        for event in resume_stream(rt.graph, thread_id, decision):
                            _merge_event(state, event)
                            yield _sse("node", _jsonable(event))
                    else:
                        state = dict(resume_incident(rt.graph, thread_id, decision))
                        yield _sse("node", _jsonable(state))
                except Exception as exc:
                    yield _sse(
                        "error",
                        {"detail": f"{type(exc).__name__}: {exc}", "thread_id": thread_id},
                    )
                    return
                rt.states[thread_id] = state
            yield _sse("final", _summary(thread_id, state))

        return StreamingResponse(events(), media_type="text/event-stream")

    @app.get("/incidents/{thread_id}")
    def get_incident(thread_id: str) -> dict:
        rt = ensure_runtime()
        state = _current_state(rt, thread_id)
        if state is None:
            raise HTTPException(status_code=404, detail=f"Unknown incident: {thread_id}")
        audit_entries = state.get("audit") or []
        if not audit_entries and rt.audit is not None:
            audit_entries = rt.audit.read_all(thread_id)
        clean_state = {k: v for k, v in state.items() if k != "__interrupt__"}
        return {
            **_summary(thread_id, state),
            "state": _jsonable(clean_state),
            "audit": _jsonable(audit_entries),
        }

    return app


def _sse(event: str, data: object) -> str:
    return f"event: {event}\ndata: {json.dumps(_jsonable(data), ensure_ascii=False)}\n\n"


def _merge_event(state: dict, event: object) -> None:
    """Merge one streamed update (raw updates shape or event dict) into state."""
    if isinstance(event, tuple) and len(event) == 2:
        event = event[1]
    if not isinstance(event, dict):
        return
    if "node" in event or "event" in event:
        update = event.get("update") or event.get("state") or event.get("output") or {}
        if isinstance(update, dict):
            _merge_update(state, update)
        return
    for node, update in event.items():
        if node == "__interrupt__":
            state["__interrupt__"] = update
        elif isinstance(update, dict):
            _merge_update(state, update)


def _merge_update(state: dict, update: dict) -> None:
    for key, val in update.items():
        if key == "audit" and isinstance(val, list):
            existing = state.setdefault("audit", [])
            seen = {json.dumps(_jsonable(e), sort_keys=True, default=str) for e in existing}
            for entry in val:
                marker = json.dumps(_jsonable(entry), sort_keys=True, default=str)
                if marker not in seen:
                    seen.add(marker)
                    existing.append(entry)
        else:
            state[key] = val


def _resume_stream_fn():
    try:
        from crisispilot import graph as graph_module
    except Exception:
        return None
    for name in ("stream_resume_incident", "resume_stream_incident", "stream_resume"):
        fn = getattr(graph_module, name, None)
        if fn is not None:
            return fn
    return None


def _snapshot_state(runtime: _Runtime, thread_id: str) -> dict | None:
    graph = runtime.graph
    get_state = getattr(graph, "get_state", None)
    if get_state is None:
        return None
    try:
        snapshot = get_state({"configurable": {"thread_id": thread_id}})
    except Exception:
        return None
    values = getattr(snapshot, "values", None)
    if isinstance(values, dict) and values:
        state = dict(values)
        # Surface a pending interrupt from snapshot tasks if present.
        for task in getattr(snapshot, "tasks", ()) or ():
            interrupts = getattr(task, "interrupts", ()) or ()
            if interrupts and "__interrupt__" not in state:
                state["__interrupt__"] = list(interrupts)
        return state
    return None


def _current_state(runtime: _Runtime, thread_id: str) -> dict | None:
    snapshot = _snapshot_state(runtime, thread_id)
    if snapshot is not None:
        runtime.states[thread_id] = snapshot
        return snapshot
    return runtime.states.get(thread_id)


def _require_pending(runtime: _Runtime, thread_id: str) -> None:
    state = _current_state(runtime, thread_id)
    if state is None:
        raise HTTPException(status_code=404, detail=f"Unknown incident: {thread_id}")
    if _interrupt_payload(state) is None:
        # No gate is waiting: refuse rather than risk a double dispatch.
        raise HTTPException(
            status_code=409,
            detail=(
                f"Incident {thread_id} has no pending operator decision "
                f"(status: {state.get('status', 'completed')})."
            ),
        )


app = create_app()

if __name__ == "__main__":  # pragma: no cover
    import uvicorn

    uvicorn.run("crisispilot.api:app", host="127.0.0.1", port=8000)
