# CrisisPilot — Guided Presentation Demo

A no-login, backend-free guided simulation of CrisisPilot's human-controlled disaster-response workflow.

> **Important:** This demo uses fictional reports and deterministic rule-based triage. It does not fetch live news, run an LLM or RAG lookup, send alerts, contact emergency services, or dispatch resources.

CrisisPilot is a **Team Beacon Builders** team project. It achieved **3rd place among 200+ teams** at the Pak Angels Generative AI Hackathon.

## Run locally

No package installation is required.

```bash
cd guided-demo
npm start
```

Open <http://localhost:4173>.

You can also serve the folder with any static file server. Opening `index.html` directly may not load the JavaScript module in every browser, so the local server is the reliable interview path.

## Verify

```bash
cd guided-demo
npm run check
```

This syntax-checks the browser code and runs the Node test suite, including a full input-matrix invariant test.

## Demo scenarios

1. **Verified flood report** — strong evidence becomes an alert recommendation, still requiring human approval.
2. **Conflicting bridge reports** — major conflict holds the decision for human review.
3. **Viral dam-failure rumor** — weak evidence and missing location produce “insufficient evidence,” not a false claim that the report is disproven.
4. **Resource allocation proposal** — strong evidence escalates to a human; nothing is dispatched.
5. **Low-severity waterlogging** — monitoring is recommended instead of a disproportionate public alert.
6. **Old earthquake screenshot** — stale, unconfirmed evidence is not amplified.

A custom report builder exposes hazard, source type, corroboration, freshness, location precision, severity, conflict, and requested action. Custom text stays in the browser.

## How the decision logic works

```text
Fictional report
  → intake and keyword triage
  → source check
  → corroboration check
  → freshness and location check
  → conflict check
  → hazard and severity check
  → human authority gate
  → recommend / hold / insufficient / escalate / monitor
```

The decision is computed instantly in the browser. The trace is then replayed one step at a time at reading pace; the page labels this honestly. The displayed logic time is the measured average of 100 local evaluations of the same input.

The evidence score is an illustrative heuristic, not a probability that a report is true. Evidence strength is shown as High, Moderate, Low, or Insufficient.

Safety invariants include:

- Missing location or unknown hazard never produces an alert recommendation.
- Major conflict always holds for human review when basic fields are present.
- Social or anonymous evidence without independent confirmation never recommends an alert or escalation.
- Resource allocation and evacuation always require a human decision.
- Weak evidence is described as unverified or insufficient, never as proven false.
- Recording a human choice changes only the simulation.

## Original hackathon system

The original Team Beacon Builders implementation used:

- Python and Streamlit
- LangChain orchestration
- Groq LLaMA-3.3-70B
- Pydantic-validated structured outputs
- Serper news with DuckDuckGo fallback
- Discord webhook alert delivery
- Survival guides, preparedness tools, and an AI chat assistant

Its five agent roles were News Agent, Alert Agent, Alert Message Agent, Chat Agent, and Alert Sender. The original code did not include RAG verification or a human-approval gate; alerts could be sent automatically. This guided demo is therefore a deterministic redesign of the decision workflow, adding evidence checks and human authority so it can be presented reliably without API keys, a backend, or live external services.

## Limitations

- Not an emergency service and not connected to official warning systems.
- Fictional scenarios do not validate real-world accuracy.
- Deterministic keyword triage can miss context, language variation, sarcasm, and multi-incident reports.
- Source quality and independence are selected inputs in the demo; a real system would need provenance tracking and authorised data partnerships.
- Production use would require field validation, privacy and security review, accessibility testing with operators, language coverage, training, and governance.

## Approval boundary

This local presentation build has not been pushed or deployed as part of this work. Public links should not be presented as showing this guided demo until the user explicitly approves a commit, push, and deployment and the public page is verified.
