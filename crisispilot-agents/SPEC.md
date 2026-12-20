# CrisisPilot LangGraph System — Build Spec (20 Dec 2026)

Project root: `~/workspace/crisispilot-presentable/crisispilot-agents/`
Python 3.12, venv at `.venv/` (already created, deps installed:
langgraph 1.3.5, langchain-groq 1.2.1, langchain-core 1.9.5, pydantic 2.14,
pydantic-settings 2.16, httpx 0.29, fastapi 0.168, uvicorn, langgraph-checkpoint-sqlite 3.2,
pytest 9.2, ruff 0.17). Use `.venv/bin/python`, `.venv/bin/pytest`, `.venv/bin/ruff`.

## Non-negotiables

- Team project (Team Beacon Builders). Award wording locked: **"3rd place among 200+ teams"**
  (Pak Angels). Never solo, never 1st/2nd/4th.
- Agents collect → verify → plan → **HUMAN decides** → alert. No alert/dispatch without
  explicit operator approval. Webhook dry-run default ON.
- Weak evidence = "insufficient/unverified", NEVER declared false.
- No API keys in code/chat/files. `.env` gitignored; `.env.example` documents keys.
- Mock mode: full graph + tests run with NO keys. Mock vs live always labelled.
- Do not touch `../guided-demo/` or original hackathon files. No push/deploy.
- Structured outputs via Pydantic schemas only — no manual text parsing.

## Layout

```
crisispilot-agents/
  pyproject.toml  README.md  .env.example  .gitignore
  crisispilot/
    __init__.py  config.py  schemas.py  state.py  verification.py
    llm.py  agents.py  graph.py  webhook.py  audit.py
    scenarios.py  cli.py  api.py
  tests/
    conftest.py  test_verification.py  test_graph.py  test_webhook.py
    test_schemas.py  test_api.py
```

## Interfaces (fixed — build exactly to these)

### config.py
`Settings(BaseSettings)` reading `.env`, prefix none, case-insensitive:
- `groq_api_key: str | None = None`
- `groq_model: str = "llama-3.3-70b-versatile"`
- `llm_mode: Literal["auto","mock","live"] = "auto"` (auto = live if key else mock)
- `llm_temperature: float = 0.1`, `llm_timeout_seconds: float = 30.0`, `llm_max_retries: int = 2`
- `webhook_url: str | None = None`
- `webhook_dry_run: bool = True`
- `serper_api_key: str | None = None` (optional corroboration search; degrade gracefully)
- `checkpoint_db: str | None = None` (sqlite path; None = in-memory)
- `audit_log_path: str = "audit_log.jsonl"`
- property `effective_llm_mode -> Literal["mock","live"]`
- `get_settings() -> Settings` (cached)

### schemas.py
Enums (str): `HazardType` (flood, earthquake, fire, storm, landslide, bridge_collapse,
dam_failure, waterlogging, other, unknown), `SourceType` (official, news, eyewitness,
social_media, anonymous, sensor), `Severity` (low, moderate, high, critical),
`EvidenceBand` (strong, moderate, weak, insufficient),
`Route` (plan_and_gate, human_review, hold, monitor),
`OperatorAction` (approve, reject, escalate, proceed, hold),
`RequestedAction` (public_alert, resource_allocation, evacuation, monitor_only, none).

Models:
- `IncidentReport`: `report_id: str` (uuid default), `title: str`, `description: str`,
  `hazard: HazardType = unknown`, `location: str | None`, `source_type: SourceType`,
  `independent_corroborations: int = 0`, `reported_minutes_ago: int | None`,
  `location_precise: bool = False`, `conflicting_reports: bool = False`,
  `requested_action: RequestedAction = none`, `reporter_severity: Severity | None = None`
- `TriageResult`: `hazard: HazardType`, `severity: Severity`, `summary: str`,
  `affected_area: str | None`, `immediate_risks: list[str]`, `reasoning: str`
- `VerificationResult`: `band: EvidenceBand`, `evidence_score: float` (0–1, labelled
  heuristic), `checks: list[EvidenceCheck]`, `conflict_detected: bool`,
  `route: Route`, `reasoning: str`, `what_would_change: list[str]`
- `EvidenceCheck`: `name: str`, `passed: bool`, `detail: str`
- `ResponsePlan`: `recommended_action: RequestedAction`, `alert_headline: str`,
  `alert_message: str`, `resource_recommendations: list[str]`,
  `safety_guidance: list[str]`, `reasoning: str`
- `OperatorDecision`: `action: OperatorAction`, `operator: str = "operator"`,
  `note: str | None = None`
- `AuditEntry`: `timestamp: datetime` (UTC), `thread_id: str`, `actor: str`,
  `action: str`, `detail: str`
- `AlertPayload`: `headline: str`, `message: str`, `severity: Severity`,
  `location: str | None`, `evidence_band: EvidenceBand`, `thread_id: str`
- `DispatchResult`: `sent: bool`, `dry_run: bool`, `detail: str`

### verification.py (deterministic rules — safety core)
`assess_evidence(report: IncidentReport, triage: TriageResult) -> VerificationResult`
Rules (mirror guided-demo invariants):
- Missing location or hazard unknown → band insufficient, route hold.
- Major conflict (`conflicting_reports`) with basic fields present → route human_review.
- social_media/anonymous with 0 independent corroborations → never plan_and_gate
  (weak/insufficient → hold, unless conflict → human_review).
- Score from: source trust (official>sensor>news>eyewitness>social>anonymous),
  corroborations, freshness (reported_minutes_ago), location_precise.
  Bands: >=0.75 strong, >=0.5 moderate, >=0.3 weak, else insufficient.
- Route: conflict→human_review; band weak/insufficient→hold;
  severity low and requested_action in (none, monitor_only)→monitor;
  else plan_and_gate. resource_allocation/evacuation always plan_and_gate
  (human gate mandatory) when band >= moderate; if band < moderate → hold/human_review per above.
- `checks` list explains every factor; `what_would_change` lists missing evidence.
- Reasoning text must be true for the inputs; never call a report false/fake.

### llm.py
- Protocol `StructuredLLM` with `mode: str` and
  `invoke_structured(schema: type[BaseModel], system: str, user: str) -> BaseModel`.
- `GroqStructuredLLM(settings)`: ChatGroq(model, temperature, timeout, max_retries,
  api_key) + `.with_structured_output(schema)`; wrap errors in `LLMError`.
- `MockStructuredLLM`: deterministic. Agents embed the report/triage/verification JSON
  in the user prompt inside a fenced ```json block; mock parses that JSON and builds
  schema instances by keyword/field rules (triage hazard/severity from text keywords +
  reporter_severity; plan text templated from hazard/severity/location).
  Must support TriageResult, VerificationNarrative (see agents), ResponsePlan.
- `get_llm(settings) -> StructuredLLM` per effective mode.

### agents.py + graph.py
State (`state.py`): `CrisisState(TypedDict, total=False)`:
`report: dict`, `triage: dict`, `verification: dict`, `plan: dict`,
`operator_decision: dict | None`, `review_decision: dict | None`,
`dispatch: dict | None`, `status: str`, `llm_mode: str`,
`audit: Annotated[list[dict], operator.add]`.
Store pydantic models as dicts in state (checkpoint-safe).

Nodes (factory `build_graph(settings, llm=None, webhook=None, audit=None, checkpointer=None)`
in graph.py; node fns in agents.py closing over deps):
- `intake`: validate report, audit entry, status=received.
- `triage`: LLM structured TriageResult (system prompt: disaster triage analyst).
- `verification`: deterministic `assess_evidence` + LLM narrative (schema
  `VerificationNarrative{reasoning: str, what_would_change: list[str]}` merged in;
  band/route/score ALWAYS from rules, never LLM). Optional Serper corroboration
  only if key set; failure degrades gracefully with audit note.
- conditional edge from verification on `verification.route`:
  plan_and_gate→planning; human_review→human_review; hold→hold; monitor→monitor.
- `planning`: LLM structured ResponsePlan.
- `human_gate`: `interrupt({...summary for operator...})`; resume value =
  OperatorDecision dict. approve→dispatch; reject→finalize; escalate→finalize
  (status escalated, NO dispatch).
- `human_review`: interrupt for conflicting evidence; proceed→planning;
  reject/hold→finalize.
- `dispatch`: only reachable after approve; single-use: if state already has
  dispatch result, skip with audit note. Webhook send (dry-run default).
- `hold` / `monitor` / `finalize`: set status, audit, END.
Every node appends audit entries (actor = node/agent name) and writes to AuditLog sink.

Checkpointer: MemorySaver default; SqliteSaver if `checkpoint_db` set.
`run_incident(graph, report, thread_id) -> dict` helper and
`resume_incident(graph, thread_id, decision: OperatorDecision) -> dict` in graph.py.
Interrupt payload must include: stage ("approval"|"review"), headline/summary,
severity, evidence band, plan (if any), allowed actions.

### webhook.py
`WebhookSender(settings)`: `send_alert(payload: AlertPayload) -> DispatchResult`.
Dry-run (default or no URL): log + return sent=False, dry_run=True, detail explains.
Live: httpx POST Discord embed JSON, timeout 10s, 2 retries w/ backoff, non-2xx → sent=False + detail. Never raise into graph.

### audit.py
`AuditLog(path)`: `record(entry: AuditEntry)` appends JSONL (create dirs),
`read_all(thread_id=None) -> list[dict]`. Thread-safe enough (lock).

### scenarios.py
`SCENARIOS: dict[str, IncidentReport]` keys: `verified_flood`, `conflicting_bridge`,
`viral_rumor`, `resource_allocation` (+ optionally `low_waterlogging`, `old_screenshot`).
Fictional data, labelled as such. Must route: flood→plan_and_gate,
bridge→human_review, rumor→hold, resource→plan_and_gate.

### cli.py
`python -m crisispilot.cli demo [--scenario NAME|all] [--auto approve|reject|escalate|proceed]`
prints each stage, pauses at interrupt for operator input (unless --auto),
shows audit trail at end, labels MOCK/LIVE + dry-run clearly.
`python -m crisispilot.cli run --json '{...}'` for custom report.
Exit code 0 on success.

### api.py
FastAPI `app`: `GET /health` (mode, dry_run), `POST /incidents` (body IncidentReport →
{thread_id, status, interrupt?}), `POST /incidents/{thread_id}/decision`
(body OperatorDecision → resumed state summary), `GET /incidents/{thread_id}`
(state + audit). In-memory graph instance from settings.

### Tests (pytest, no keys, mock mode forced)
- verification matrix invariants (unknown hazard/missing location→hold;
  social+0 corroboration never plan_and_gate; conflict→human_review;
  resource/evacuation with moderate+ band→plan_and_gate; weak never "false" wording).
- graph: 4 scenarios route correctly; interrupt pauses; approve→dispatch dry-run;
  reject→no dispatch; escalate→no dispatch; review proceed→planning→gate;
  double-resume does not double-dispatch.
- webhook dry-run + mocked httpx live success/failure.
- schemas validation; api health + incident flow via TestClient.
- conftest: settings fixture (mock, dry-run, tmp audit path), graph fixture.

### README.md
Professional: problem, architecture mermaid diagram, agents table, human-in-the-loop
design, mock vs live, setup (venv, .env from .env.example, Groq key from
console.groq.com, Discord webhook steps), CLI + API usage, tests, honest limitations
(heuristic score, simulated scenarios, not for real emergency use), team credit +
"3rd place among 200+ teams", relation to original hackathon prototype + guided demo
(this is the professional rebuild adding verification + human gate the original lacked).

### pyproject.toml
name crisispilot-agents, python >=3.11, pinned deps (installed versions),
ruff config (line-length 100), pytest config (testpaths tests).

## USER CORRECTION 20 Dec 20:46 PKT — LIVE FIRST, NO MOCK DEMO (supersedes mock sections above)

- LIVE Groq is the primary and only product mode. Real LLM calls in every agent,
  real webhook POST after human approval, real-time streaming of agent steps.
- Missing GROQ_API_KEY → clear setup error telling exactly where to put the key
  (.env in project root, GROQ_API_KEY=...). NO silent mock fallback.
- Fake LLM exists ONLY inside pytest (tests/conftest.py test double), labelled tests.
  No mock demo mode as a feature. Remove MockStructuredLLM from llm.py product code;
  get_llm(settings) returns GroqStructuredLLM or raises SetupError with instructions.
  build_graph(llm=...) injection remains for tests.
- Config: drop llm_mode auto/mock. Settings: groq_api_key, groq_model, temperature,
  timeout, retries, webhook_url, webhook_dry_run default FALSE (explicit opt-in only),
  serper_api_key optional, checkpoint_db, audit_log_path.
  Dispatch with no webhook_url → DispatchResult sent=False with clear setup detail
  (never crash, never pretend sent). Dry-run only when explicitly enabled.
- Streaming: graph.py provides stream_incident(graph, report, thread_id) yielding
  live node updates (stream_mode="updates"; include token/message streaming if clean
  with structured output). CLI demo prints each agent step as it happens
  (node started/finished, verification reasoning, plan, interrupt prompt).
  API: add SSE streaming endpoint if clean, else document CLI as streaming surface.
- Scenarios remain fictional SAMPLE REPORTS (input data) processed by real agents —
  label them "sample reports", never "simulation/mock".
- README: live-first setup, exact 2-minute Groq + webhook connection steps,
  smoke-test command; state live verification happens once keys are added.
