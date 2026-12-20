import { SCENARIOS, evaluateReport, formatLatency, measureLatency } from './logic.mjs';

const form = document.querySelector('#report-form');
const scenarioGrid = document.querySelector('#scenario-grid');
const runButton = document.querySelector('#run-button');
const resetButton = document.querySelector('#reset-button');
const charCount = document.querySelector('#char-count');
const resultEmpty = document.querySelector('#result-empty');
const emptyText = document.querySelector('#empty-text');
const resultContent = document.querySelector('#result-content');
const resultTitle = document.querySelector('#result-title');
const pipelineState = document.querySelector('#pipeline-state');
const stages = [...document.querySelectorAll('.stage')];
const latencyTag = document.querySelector('#latency-tag');
const outcomeBox = document.querySelector('#outcome-box');
const outcomeIcon = document.querySelector('#outcome-icon');
const outcomeLabel = document.querySelector('#outcome-label');
const outcomeSub = document.querySelector('#outcome-sub');
const evidenceBand = document.querySelector('#evidence-band');
const evidenceScore = document.querySelector('#evidence-score');
const scoreFill = document.querySelector('#score-fill');
const reasons = document.querySelector('#reasons');
const nextStep = document.querySelector('#next-step');
const whatWouldChange = document.querySelector('#what-would-change');
const draftBox = document.querySelector('#draft-box');
const draftTitle = document.querySelector('#draft-title');
const draftBody = document.querySelector('#draft-body');
const draftNote = document.querySelector('#draft-note');
const trace = document.querySelector('#trace');
const traceEmpty = document.querySelector('#trace-empty');
const humanActions = document.querySelector('#human-actions');
const humanDecision = document.querySelector('#human-decision');
const auditLog = document.querySelector('#audit-log');
const statTotal = document.querySelector('#stat-total');
const statPositive = document.querySelector('#stat-positive');
const statHeld = document.querySelector('#stat-held');
const statLatency = document.querySelector('#stat-latency');

let timers = [];
let auditStarted = false;
let loadingScenario = false;
const stats = { total: 0, positive: 0, held: 0 };
const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches;

const ACTION_LABELS = {
  'approve-draft': 'Approve draft',
  escalate: 'Escalate to operator',
  monitor: 'Monitor',
  hold: 'Hold for verification',
  reject: 'Reject / do not alert',
};

const OUTCOME_SUB = {
  recommend: 'Agents propose this alert. A human must approve before anything is sent.',
  escalate: 'This is a consequential action — a human operator must decide.',
  hold: 'Do not alert yet. A human must resolve the uncertainty first.',
  insufficient: 'Evidence is too weak to alert. Unverified is not the same as proven false.',
  monitor: 'No public alert. Keep watching trusted sources.',
};

const OUTCOME_ICONS = {
  recommend: '<svg viewBox="0 0 24 24" focusable="false"><path d="M12 3l7 3v5c0 4.6-3 8.4-7 10-4-1.6-7-5.4-7-10V6l7-3z" fill="none" stroke="currentColor" stroke-width="2" stroke-linejoin="round"/><path d="M9 12l2 2 4-4" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/></svg>',
  escalate: '<svg viewBox="0 0 24 24" focusable="false"><path d="M12 4L2.8 20h18.4L12 4z" fill="none" stroke="currentColor" stroke-width="2" stroke-linejoin="round"/><path d="M12 10v4.5" stroke="currentColor" stroke-width="2" stroke-linecap="round"/><circle cx="12" cy="17.2" r="1.15" fill="currentColor"/></svg>',
  hold: '<svg viewBox="0 0 24 24" focusable="false"><circle cx="12" cy="12" r="9" fill="none" stroke="currentColor" stroke-width="2"/><path d="M9.5 8.5v7M14.5 8.5v7" stroke="currentColor" stroke-width="2.2" stroke-linecap="round"/></svg>',
  insufficient: '<svg viewBox="0 0 24 24" focusable="false"><circle cx="10.5" cy="10.5" r="6.5" fill="none" stroke="currentColor" stroke-width="2"/><path d="M15.5 15.5L21 21" stroke="currentColor" stroke-width="2" stroke-linecap="round"/><path d="M8 8l5 5M13 8l-5 5" stroke="currentColor" stroke-width="2" stroke-linecap="round"/></svg>',
  monitor: '<svg viewBox="0 0 24 24" focusable="false"><path d="M2.5 12S6 5.5 12 5.5 21.5 12 21.5 12 18 18.5 12 18.5 2.5 12 2.5 12z" fill="none" stroke="currentColor" stroke-width="2" stroke-linejoin="round"/><circle cx="12" cy="12" r="3.2" fill="none" stroke="currentColor" stroke-width="2"/></svg>',
};

// Trace step names come from logic.mjs; map each check to its pipeline stage.
function stageForStep(step) {
  const name = step.toLowerCase();
  if (name.includes('intake')) return 0;
  if (name.includes('source') || name.includes('corroboration') || name.includes('freshness') || name.includes('conflict')) return 1;
  if (name.includes('hazard')) return 2;
  if (name.includes('human')) return 3;
  return 1;
}

const STATUS_WORD = { pass: 'Passed', warn: 'Caution', fail: 'Failed' };
const STATUS_RANK = { pass: 0, warn: 1, fail: 2 };

function clearTimers() {
  timers.forEach((timer) => window.clearTimeout(timer));
  timers = [];
}

function timestamp() {
  const now = new Date();
  const pad = (value, length = 2) => String(value).padStart(length, '0');
  return `${pad(now.getHours())}:${pad(now.getMinutes())}:${pad(now.getSeconds())}.${pad(now.getMilliseconds(), 3)}`;
}

function audit(message) {
  if (!auditStarted) {
    auditLog.replaceChildren();
    auditStarted = true;
  }
  const item = document.createElement('li');
  const time = document.createElement('span');
  time.className = 'audit-time';
  time.textContent = timestamp();
  item.append(time, document.createTextNode(`  ${message}`));
  auditLog.append(item);
  auditLog.scrollTop = auditLog.scrollHeight;
}

function setStage(index, state, statusText) {
  const stage = stages[index];
  stage.classList.remove('active', 'done', 'done-warn', 'done-fail', 'awaiting');
  if (state) stage.classList.add(state);
  stage.querySelector('.stage-status').textContent = statusText;
}

function resetPipeline() {
  stages.forEach((_, index) => setStage(index, '', 'Idle'));
  pipelineState.textContent = 'IDLE';
  pipelineState.className = 'pipeline-state';
}

function setPipelineState(text, className) {
  pipelineState.textContent = text;
  pipelineState.className = `pipeline-state ${className}`;
}

function updateCharCount() {
  charCount.textContent = `${form.elements.text.value.length} / 1200`;
}

function setForm(input, title) {
  loadingScenario = true;
  document.querySelector('#form-title').textContent = title;
  form.elements.text.value = input.text;
  form.elements.place.value = input.place ?? '';
  for (const name of ['hazard', 'source', 'corroboration', 'freshness', 'location', 'severity', 'conflict', 'action']) {
    form.elements[name].value = String(input[name]);
  }
  updateCharCount();
  loadingScenario = false;
}

function readForm() {
  return {
    text: form.elements.text.value,
    place: form.elements.place.value,
    hazard: form.elements.hazard.value,
    source: form.elements.source.value,
    corroboration: Number(form.elements.corroboration.value),
    freshness: form.elements.freshness.value,
    location: form.elements.location.value,
    severity: form.elements.severity.value,
    conflict: form.elements.conflict.value,
    action: form.elements.action.value,
  };
}

function listInto(element, values) {
  element.replaceChildren(...values.map((value) => {
    const item = document.createElement('li');
    item.textContent = value;
    return item;
  }));
}

function renderHumanActions(result) {
  humanActions.replaceChildren();
  humanDecision.textContent = '';
  for (const action of result.humanActions) {
    const button = document.createElement('button');
    button.type = 'button';
    button.textContent = ACTION_LABELS[action];
    button.setAttribute('aria-pressed', 'false');
    if (action === 'approve-draft' || action === 'escalate') button.className = 'primary-action';
    if (action === 'reject') button.className = 'danger-action';
    button.addEventListener('click', () => {
      humanDecision.textContent = `Recorded in this simulation: ${ACTION_LABELS[action]}. This changes only this simulation — nothing was sent or dispatched.`;
      audit(`Human operator chose: ${ACTION_LABELS[action]}. No external action taken.`);
      humanActions.querySelectorAll('button').forEach((item) => {
        item.disabled = true;
        item.setAttribute('aria-pressed', item === button ? 'true' : 'false');
      });
      button.classList.add('chosen');
      setStage(3, 'done', 'Decided');
      setPipelineState('DECIDED', 'decided');
      resultTitle.textContent = 'Human decision recorded (simulation only)';
    });
    humanActions.append(button);
  }
}

function revealDecision(result) {
  resultEmpty.hidden = true;
  resultEmpty.classList.remove('verifying');
  resultContent.hidden = false;
  resultTitle.textContent = 'Assessment complete — awaiting human decision';
  setPipelineState('AWAITING HUMAN', 'awaiting');
  setStage(3, 'awaiting', 'Your decision');
  outcomeBox.className = `outcome ${result.outcome}`;
  outcomeIcon.innerHTML = OUTCOME_ICONS[result.outcome] ?? '';
  outcomeLabel.textContent = result.outcomeLabel;
  outcomeSub.textContent = OUTCOME_SUB[result.outcome] ?? '';
  evidenceBand.textContent = result.evidenceBand;
  evidenceScore.textContent = `${result.score}/100`;
  // Let the bar animate from its previous width.
  requestAnimationFrame(() => { scoreFill.style.width = `${result.score}%`; });
  listInto(reasons, result.reasons);
  nextStep.textContent = result.nextStep;
  listInto(whatWouldChange, result.whatWouldChange);

  if (result.alertDraft) {
    draftBox.hidden = false;
    draftTitle.textContent = result.alertDraft.title;
    draftBody.textContent = result.alertDraft.body;
    draftNote.textContent = result.alertDraft.note;
  } else {
    draftBox.hidden = true;
  }

  renderHumanActions(result);
  runButton.disabled = false;
  audit(`Decision: ${result.outcomeLabel}. Evidence ${result.evidenceBand}, illustrative score ${result.score}/100. Awaiting human operator.`);
}

function renderTrace(items, result) {
  trace.replaceChildren();
  traceEmpty.hidden = true;
  const icons = { pass: '✓', warn: '!', fail: '×' };
  // Worst status seen per stage, so a finished stage keeps its honest colour.
  const worst = [null, null, null, null];

  items.forEach((entry, index) => {
    const render = () => {
      const stageIndex = stageForStep(entry.step);
      if (!worst[stageIndex] || STATUS_RANK[entry.status] > STATUS_RANK[worst[stageIndex]]) {
        worst[stageIndex] = entry.status;
      }
      // Earlier stages are finished; the current one is checking.
      for (let i = 0; i < stageIndex; i += 1) {
        const state = worst[i] === 'fail' ? 'done-fail' : worst[i] === 'warn' ? 'done-warn' : 'done';
        setStage(i, state, worst[i] ? STATUS_WORD[worst[i]] : 'Done');
      }
      setStage(stageIndex, 'active', 'Checking…');

      const item = document.createElement('li');
      item.className = entry.status;
      const icon = document.createElement('span');
      icon.className = 'icon';
      icon.textContent = icons[entry.status];
      icon.setAttribute('aria-label', STATUS_WORD[entry.status]);
      const body = document.createElement('div');
      const step = document.createElement('div');
      step.className = 'step-name';
      step.textContent = entry.step;
      const title = document.createElement('strong');
      title.textContent = entry.title;
      const detail = document.createElement('p');
      detail.textContent = entry.detail;
      body.append(step, title, detail);
      item.append(icon, body);
      trace.append(item);
      trace.scrollTop = trace.scrollHeight;
      audit(`[${entry.step}] ${entry.title} — ${STATUS_WORD[entry.status]}.`);

      if (index === items.length - 1) {
        // Planning keeps its honest colour; the gate hands over to the human.
        for (let i = 0; i < 3; i += 1) {
          const state = worst[i] === 'fail' ? 'done-fail' : worst[i] === 'warn' ? 'done-warn' : 'done';
          setStage(i, state, worst[i] ? STATUS_WORD[worst[i]] : 'Done');
        }
        revealDecision(result);
      }
    };
    if (reducedMotion) render();
    else timers.push(window.setTimeout(render, index * 180));
  });
}

function runAssessment() {
  clearTimers();
  const input = readForm();
  const result = evaluateReport(input);
  const latency = measureLatency(input, 100);
  const latencyText = formatLatency(latency);

  stats.total += 1;
  if (result.outcome === 'recommend' || result.outcome === 'escalate') stats.positive += 1;
  if (result.outcome === 'hold' || result.outcome === 'insufficient') stats.held += 1;
  statTotal.textContent = String(stats.total);
  statPositive.textContent = String(stats.positive);
  statHeld.textContent = String(stats.held);
  statLatency.textContent = latencyText;
  latencyTag.textContent = `Logic measured: ${latencyText} avg / 100 local runs`;

  resetPipeline();
  setPipelineState('RUNNING', 'running');
  resultTitle.textContent = 'Agents verifying the report…';
  resultContent.hidden = true;
  resultEmpty.hidden = false;
  resultEmpty.classList.add('verifying');
  emptyText.textContent = 'Agents are verifying this report…';
  scoreFill.style.width = '0';
  runButton.disabled = !reducedMotion;

  audit(`Verification started for simulated ${result.input.hazard} report (requested action: ${result.input.action}).`);
  renderTrace(result.trace, result);
}

for (const scenario of SCENARIOS) {
  const button = document.createElement('button');
  button.type = 'button';
  button.className = 'scenario-card';
  button.setAttribute('aria-pressed', 'false');
  const title = document.createElement('strong');
  title.textContent = scenario.title;
  const summary = document.createElement('span');
  summary.textContent = scenario.summary;
  button.append(title, summary);
  button.addEventListener('click', () => {
    scenarioGrid.querySelectorAll('.scenario-card').forEach((card) => card.setAttribute('aria-pressed', 'false'));
    button.setAttribute('aria-pressed', 'true');
    setForm(scenario.input, scenario.title);
    audit(`Loaded fictional scenario: ${scenario.title}.`);
  });
  scenarioGrid.append(button);
}

form.addEventListener('input', () => {
  updateCharCount();
  if (loadingScenario) return;
  // A hand-edited report is no longer the loaded scenario.
  scenarioGrid.querySelectorAll('.scenario-card').forEach((card) => card.setAttribute('aria-pressed', 'false'));
  document.querySelector('#form-title').textContent = 'Custom simulated report';
});

form.addEventListener('submit', (event) => {
  event.preventDefault();
  runAssessment();
});

resetButton.addEventListener('click', () => {
  clearTimers();
  setForm(SCENARIOS[0].input, SCENARIOS[0].title);
  scenarioGrid.querySelectorAll('.scenario-card').forEach((card, index) => {
    card.setAttribute('aria-pressed', index === 0 ? 'true' : 'false');
  });
  resetPipeline();
  resultContent.hidden = true;
  resultEmpty.hidden = false;
  resultEmpty.classList.remove('verifying');
  emptyText.textContent = 'Load a scenario or describe a problem, then run agent verification.';
  resultTitle.textContent = 'Idle — awaiting a report';
  latencyTag.textContent = 'Logic time not measured';
  trace.replaceChildren();
  traceEmpty.hidden = false;
  runButton.disabled = false;
  audit('Console reset to the verified flood scenario. Session counts were kept.');
});

setForm(SCENARIOS[0].input, SCENARIOS[0].title);
scenarioGrid.querySelector('.scenario-card')?.setAttribute('aria-pressed', 'true');
