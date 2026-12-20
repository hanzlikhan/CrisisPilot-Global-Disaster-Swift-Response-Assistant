# CrisisPilot — Multi-Agent Disaster Response with a Human Gate

CrisisPilot is a multi-agent disaster-response pipeline built with
[LangGraph](https://langchain-ai.github.io/langgraph/). Specialist agents
**collect → verify → plan**, then a **human operator decides**, and only
after explicit approval does the system send a real alert (Discord webhook).
Every step streams live in the terminal, and every action is written to an
audit log.

It is **live-first**: real [Groq](https://groq.com) LLM calls in every
agent, a real webhook POST after approval. There is no mock or demo mode —
connect two keys (2 minutes, below) and it runs for real.

> **Team project** by **Team Beacon Builders**. The original CrisisPilot
> prototype won **3rd place among 200+ teams** at the Pak Angels Generative
> AI Hackathon. This repository is the professional rebuild (see
> [Relation to the original prototype](#relation-to-the-original-prototype)).

## The problem

During a disaster, reports arrive faster than humans can check them — and
some are wrong. A viral rumour can trigger a panic evacuation; a real flood
warning buried in noise can be missed. Fully automated alerting is
dangerous, but fully manual triage is too slow.

CrisisPilot splits the work by what each side is good at:

- **Agents** do the fast, structured legwork: triage the report, score the
  evidence with deterministic rules, draft a response plan and alert text.
- **Deterministic rules — not the LLM — decide** whether evidence is strong
  enough to proceed, needs human review, or must be held as unverified.
- **A human operator makes the consequential call.** No alert is ever sent
  without explicit approval at the human gate.
- **Weak evidence is labelled "insufficient / unverified" — never declared
  false.** Absence of corroboration is not proof a report is wrong.

## Architecture

```mermaid
flowchart TD
    R[Incident report] --> I[Intake]
    I --> T[Triage agent<br/>live Groq, structured output]
    T --> V[Verification<br/>deterministic evidence rules<br/>+ LLM narrative]
    V -->|strong / moderate evidence| P[Planning agent<br/>live Groq, structured output]
    V -->|conflicting reports| HR{{Human review<br/>interrupt}}
    V -->|weak / insufficient evidence| H[Hold<br/>unverified, no alert]
    V -->|low severity, monitor only| M[Monitor]
    HR -->|proceed| P
    HR -->|reject / hold| F[Finalize<br/>no dispatch]
    P --> G{{Human approval gate<br/>interrupt}}
    G -->|approve| D[Dispatch<br/>real Discord webhook POST]
    G -->|reject| F
    G -->|escalate| E[Escalated<br/>no dispatch]
    D --> F
```

State is checkpointed (in-memory by default, SQLite if `CHECKPOINT_DB` is
set), so a paused approval gate can be resumed later — including from a
different process when using SQLite. All agent outputs are Pydantic
schemas via structured output; there is no free-text parsing anywhere.

### Agents and nodes

| Node | Type | What it does |
| --- | --- | --- |
| `intake` | deterministic | Validates the report, opens the audit trail |
| `triage` | live LLM (Groq) | Classifies hazard + severity, summarises, lists immediate risks |
| `verification` | **deterministic rules** + live news + LLM narrative | Queries live headlines (Serper Google News) for hazard + location, then scores evidence (source trust, corroborations incl. independent news sources, freshness, location precision), detects conflicts, chooses the route. Band/route/score always come from the rules — the LLM only writes the explanation and may cite the headlines |
| `planning` | live LLM (Groq) | Drafts the response plan, alert headline/message, resource and safety guidance |
| `human_review` | **human interrupt** | Conflicting evidence: operator chooses proceed / reject / hold |
| `human_gate` | **human interrupt** | Operator sees severity, evidence band, and the full plan, then approves / rejects / escalates |
| `dispatch` | webhook | Reachable **only** after approval; single-use per incident; POSTs a Discord embed |
| `hold` / `monitor` / `finalize` | deterministic | Terminal states with audit entries; no alert sent |

### Human-in-the-loop design

The gate is a LangGraph `interrupt()`: the graph genuinely pauses and
checkpoints its state until an operator decision resumes it. The interrupt
payload shows the operator the stage (`approval` or `review`), headline,
severity, evidence band, the drafted plan, and the allowed actions.

Safety properties, enforced by graph structure rather than prompts:

- `dispatch` has exactly one inbound path — approval at `human_gate`.
  Reject and escalate finalize **without** dispatching.
- Consequential requests (`resource_allocation`, `evacuation`) with
  adequate evidence always route through planning **and** the gate.
- Uncorroborated social-media/anonymous reports can never reach planning.
- Dispatch is single-use: resuming an already-approved thread a second
  time does not send a second alert.
- Every node appends to the audit log (`audit_log.jsonl` by default):
  who acted, what they did, on which thread.

### Live-news verification (Serper)

Verification does not only trust the report's own fields. When
`SERPER_API_KEY` is set, the verification agent first queries
[Serper](https://serper.dev) Google News for the triaged hazard + location
(past week, up to 10 headlines), then the deterministic rules count that
evidence:

- Each **distinct non-social news domain** whose headline/snippet matches
  the hazard and location counts as **one independent corroboration**
  (+0.10 to the heuristic score; report-supplied + news corroborations are
  capped at 3 combined). Social-media domains are shown but never counted.
- A matching headline that **contradicts** the report (denial, false-alarm,
  "intact", "all clear" language) flags a conflict and routes the incident
  to **human review** — it never auto-declares the report false.
- **No matching headlines changes nothing.** Absence of coverage is not
  evidence a report is false; the incident is judged on its own evidence.
- The actual headlines — title, source, date, link, and their
  corroborating/conflicting/unrelated classification — are stored in the
  verification result, streamed in the CLI, returned by the API, and
  written to the audit log, so the operator sees the evidence, not just a
  score. The LLM narrative may cite them by source and date.
- If Serper times out or errors, verification **degrades to rules-only**
  with the failure noted in the audit trail. The pipeline never depends on
  the search being up, and a failed search never counts against a report.
- Without `SERPER_API_KEY`, live news is off (`serper_configured: false`
  in `GET /health`) and verification is rules-only — stated honestly in
  every audit trail, never silently faked.

Search results are **evidence, not ground truth**: matching is
keyword-based over titles/snippets, headlines can be wrong or recycled,
and the human gate remains the final decision.

## Connect it live (2 minutes)

You need two free keys for the core pipeline, plus one optional free key for live-news verification.

### 1. Groq API key (the agents' brain)

1. Go to [console.groq.com](https://console.groq.com) and sign in.
2. Open **API Keys** → **Create API Key** → copy the key.
3. Put it in `.env` as `GROQ_API_KEY=...` (step 3 below).

Default model: `llama-3.3-70b-versatile`. Model availability changes —
check [console.groq.com/docs/models](https://console.groq.com/docs/models)
for the current list and set `GROQ_MODEL` in `.env` if needed.

### 2. Discord webhook URL (where approved alerts land)

1. In your Discord server: **Server Settings → Integrations → Webhooks →
   New Webhook**.
2. Pick the channel alerts should post to → **Copy Webhook URL**.
3. Put it in `.env` as `WEBHOOK_URL=...`.

### 3. Serper API key (live-news verification, optional but recommended)

1. Sign up at [serper.dev](https://serper.dev) — signup includes
   **2,500 free queries, no credit card** (checked Dec 2026; verify current
   terms on the site). Each incident verification uses one query.
2. Copy the API key from the dashboard.
3. Put it in `.env` as `SERPER_API_KEY=...`, or paste it into the
   `SERPER_API_KEY` environment variable in your hosting dashboard
   (e.g. Render → service → Environment) and redeploy.
4. Check `GET /health` — `serper_configured` should be `true`.

### 4. Install and configure

```bash
cd crisispilot-agents
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"
cp .env.example .env   # then paste GROQ_API_KEY and WEBHOOK_URL into .env
```

`.env` is gitignored. Never commit it or paste keys into code or chat.
If `GROQ_API_KEY` is missing, the app stops immediately with a setup error
telling you exactly where to put it — it never silently falls back to
anything fake. If `WEBHOOK_URL` is missing, an approved dispatch reports
`sent=false` with a clear setup message instead of pretending to send.

> Want to rehearse without posting to Discord? Set `WEBHOOK_DRY_RUN=true`
> in `.env` — approved alerts are then logged instead of sent. It is
> **false by default**; dry-run is an explicit opt-in only.

### 5. Smoke test

```bash
.venv/bin/python -m crisispilot.cli demo --scenario verified_flood
```

What success looks like:

1. Agent steps **stream live** in the terminal as they happen — intake,
   triage (hazard/severity from the real model), verification (evidence
   band, route, and the reasoning), then the drafted plan.
2. The run **pauses at the human approval gate** and asks you to decide.
3. Type `approve` → a **real message appears in your Discord channel**
   with the alert headline, severity, location, and evidence band.
4. The audit trail for the run is printed at the end.

Try the other sample reports to see the safety routes:
`conflicting_bridge` (pauses for human review of conflicting evidence),
`viral_rumor` (held as unverified — no plan, no alert),
`resource_allocation` (plans, then still requires your approval).

> **Honest status:** live Groq/webhook verification happens once you add
> your keys — that is the smoke test above. The sample reports are
> fictional input data, but they are processed by the real agents, in real
> time, exactly like a report you submit yourself.

## Usage

### CLI

```bash
# Interactive demo with a sample report (pauses at the gate for your input)
.venv/bin/python -m crisispilot.cli demo --scenario verified_flood
.venv/bin/python -m crisispilot.cli demo --scenario all

# Non-interactive: pre-answer the gate (approve | reject | escalate | proceed)
.venv/bin/python -m crisispilot.cli demo --scenario verified_flood --auto approve

# Your own report as JSON
.venv/bin/python -m crisispilot.cli run --json '{
  "title": "River flooding near the main bridge",
  "description": "Water has entered homes in the riverside settlement.",
  "hazard": "flood",
  "location": "Riverside settlement, District X",
  "source_type": "official",
  "independent_corroborations": 3,
  "reported_minutes_ago": 15,
  "location_precise": true,
  "requested_action": "public_alert",
  "reporter_severity": "high"
}'
```

### API

```bash
.venv/bin/uvicorn crisispilot.api:app --port 8000
```

| Endpoint | Purpose |
| --- | --- |
| `GET /health` | Live configuration status (model, dry-run on/off) |
| `POST /incidents` | Submit an `IncidentReport`; returns `thread_id`, status, and the interrupt payload if the graph paused at a gate |
| `POST /incidents/{thread_id}/decision` | Resume a paused gate with an `OperatorDecision` (`approve` / `reject` / `escalate` / `proceed` / `hold`) |
| `GET /incidents/{thread_id}` | Current state + audit trail for the thread |

Example:

```bash
curl -X POST localhost:8000/incidents -H 'Content-Type: application/json' -d '{
  "title": "River flooding near the main bridge",
  "description": "Water has entered homes in the riverside settlement.",
  "hazard": "flood", "location": "Riverside settlement, District X",
  "source_type": "official", "independent_corroborations": 3,
  "reported_minutes_ago": 15, "location_precise": true,
  "requested_action": "public_alert", "reporter_severity": "high"
}'
# -> {"thread_id": "...", "status": "...", "interrupt": {"stage": "approval", ...}}

curl -X POST localhost:8000/incidents/<thread_id>/decision \
  -H 'Content-Type: application/json' \
  -d '{"action": "approve", "operator": "duty-officer"}'
```

The CLI is the real-time streaming surface (each agent step printed as it
happens, via LangGraph `stream_mode="updates"`).

### Configuration reference

All settings live in `.env` (see `.env.example` for comments):
`GROQ_API_KEY` (required), `WEBHOOK_URL` (required for real alerts),
`GROQ_MODEL`, `LLM_TEMPERATURE`, `LLM_TIMEOUT_SECONDS`, `LLM_MAX_RETRIES`,
`WEBHOOK_DRY_RUN` (default `false`), `SERPER_API_KEY` (live-news
verification; unset = rules-only), `SERPER_TIMEOUT_SECONDS` (default 8),
`SERPER_MAX_RETRIES` (default 1), `SERPER_MAX_RESULTS` (default 10),
`CHECKPOINT_DB` (optional SQLite checkpoint path),
`AUDIT_LOG_PATH`.

## Tests

```bash
.venv/bin/python -m pytest
.venv/bin/ruff check .
```

The suite covers the verification-rule matrix (routing invariants),
live-news corroboration/conflict/degradation with mocked Serper HTTP
(test double for the network only),
graph routing for all sample reports, interrupt pause/resume, approve →
exactly one dispatch, reject/escalate → no dispatch, double-resume safety,
streaming order, webhook behaviour (no-URL, explicit dry-run, live POST
success/failure), schema validation, and the API contract.

To run offline and deterministically, tests inject **test doubles** for
the LLM and webhook sender (in `tests/conftest.py`, clearly labelled).
That is a testing technique only — the product itself has no mock mode
and always calls live Groq. The doubles verify routing/interrupt/dispatch
logic; live model and Discord behaviour is verified by the smoke test
above once keys are added.

## Honest limitations

- **Not for real emergency use.** This is a research/portfolio system
  with no user authentication on the API and no operational hardening.
  In a real emergency, follow official channels.
- **The evidence score is a heuristic, not a probability.** It is a
  transparent weighted score over source trust, corroboration count,
  freshness, and location precision, banded as strong / moderate / weak /
  insufficient. "0.8" does not mean "80% likely true".
- **Sample reports are fictional.** The scenarios are invented input data
  for exercising the pipeline; the agents processing them are real.
- **The LLM can still be wrong** in triage and planning text. That is why
  routing is deterministic and a human approves every alert — but the
  operator must actually read the plan before approving.
- **Live news is evidence, not ground truth.** Serper headlines are matched
  by keywords over titles/snippets; a corroborating headline raises the
  corroboration count inside the rules and a conflicting one forces human
  review, but headlines can be wrong, recycled, or about a different event
  with the same place name. No matching coverage never counts against a
  report, and the system never declares a report false.
- **No live data feeds beyond news search.** No sensor, weather, or
  official alert integrations; sample reports are fictional input.
- Single-process by default: in-memory checkpoints vanish on restart
  unless `CHECKPOINT_DB` points to a SQLite file.

## Relation to the original prototype

CrisisPilot began as a hackathon prototype by **Team Beacon Builders**,
which won **3rd place among 200+ teams** at the Pak Angels Generative AI
Hackathon. The original demonstrated multi-agent disaster response, but it
lacked two things a real system needs: an evidence-verification stage and
a human approval gate before alerting.

This repository is the professional rebuild that adds them: deterministic
verification rules, a LangGraph human-in-the-loop interrupt, structured
outputs throughout, checkpointing, an audit log, a CLI with live
streaming, and an HTTP API. A separate guided demo accompanies the
project for walkthrough purposes; this codebase is the real, runnable
system behind it.

## Credits

Built by **Team Beacon Builders** — a team project. Original prototype:
**3rd place among 200+ teams**, Pak Angels Generative AI Hackathon.
