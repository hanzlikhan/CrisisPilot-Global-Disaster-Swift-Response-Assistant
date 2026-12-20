import { SCENARIOS, evaluateReport, formatLatency, measureLatency } from './logic.mjs';

const form = document.querySelector('#report-form');
const scenarioGrid = document.querySelector('#scenario-grid');
const runButton = document.querySelector('#run-button');
const resetButton = document.querySelector('#reset-button');
const resultEmpty = document.querySelector('#result-empty');
const resultContent = document.querySelector('#result-content');
const resultTitle = document.querySelector('#result-title');
const latencyTag = document.querySelector('#latency-tag');
const outcomeBox = document.querySelector('#outcome-box');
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
const humanActions = document.querySelector('#human-actions');
const humanDecision = document.querySelector('#human-decision');
const auditLog = document.querySelector('#audit-log');
const statTotal = document.querySelector('#stat-total');
const statPositive = document.querySelector('#stat-positive');
const statHeld = document.querySelector('#stat-held');
const statLatency = document.querySelector('#stat-latency');

let timers = [];
let auditStarted = false;
const stats = { total: 0, positive: 0, held: 0 };
const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches;

const ACTION_LABELS = {
  'approve-draft': 'Approve simulated draft',
  escalate: 'Record escalation decision',
  monitor: 'Record monitoring decision',
  hold: 'Hold for verification',
  reject: 'Reject / do not alert',
};

function clearTimers() {
  timers.forEach((timer) => window.clearTimeout(timer));
  timers = [];
}

function audit(message) {
  if (!auditStarted) {
    auditLog.replaceChildren();
    auditStarted = true;
  }
  const item = document.createElement('li');
  const time = new Date().toLocaleTimeString([], { hour12: false, fractionalSecondDigits: 3 });
  item.textContent = `${time} — ${message}`;
  auditLog.append(item);
  auditLog.scrollTop = auditLog.scrollHeight;
}

function setForm(input, title) {
  document.querySelector('#form-title').textContent = title;
  form.elements.text.value = input.text;
  form.elements.place.value = input.place ?? '';
  for (const name of ['hazard', 'source', 'corroboration', 'freshness', 'location', 'severity', 'conflict', 'action']) {
    form.elements[name].value = String(input[name]);
  }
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

function renderTrace(items) {
  trace.replaceChildren();
  const icons = { pass: '✓', warn: '!', fail: '×' };
  items.forEach((entry, index) => {
    const render = () => {
      const item = document.createElement('li');
      item.className = entry.status;
      const icon = document.createElement('span');
      icon.className = 'icon';
      icon.textContent = icons[entry.status];
      icon.setAttribute('aria-label', entry.status);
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
      if (index === items.length - 1) runButton.disabled = false;
    };
    if (reducedMotion) render();
    else timers.push(window.setTimeout(render, index * 180));
  });
}

function renderHumanActions(result) {
  humanActions.replaceChildren();
  humanDecision.textContent = '';
  for (const action of result.humanActions) {
    const button = document.createElement('button');
    button.type = 'button';
    button.textContent = ACTION_LABELS[action];
    button.addEventListener('click', () => {
      humanDecision.textContent = `Recorded in this simulation: ${ACTION_LABELS[action]}. Nothing was sent or dispatched.`;
      audit(`Human operator chose: ${ACTION_LABELS[action]}. No external action taken.`);
      humanActions.querySelectorAll('button').forEach((item) => { item.disabled = true; });
    });
    humanActions.append(button);
  }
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

  resultEmpty.hidden = true;
  resultContent.hidden = false;
  resultTitle.textContent = 'Assessment complete';
  latencyTag.textContent = `Logic measured: ${latencyText} avg / 100 local runs`;
  outcomeBox.className = `outcome ${result.outcome}`;
  outcomeBox.textContent = result.outcomeLabel;
  evidenceBand.textContent = result.evidenceBand;
  evidenceScore.textContent = `${result.score}/100`;
  scoreFill.style.width = `${result.score}%`;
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

  runButton.disabled = !reducedMotion;
  renderTrace(result.trace);
  renderHumanActions(result);
  audit(`Assessed simulated ${result.input.hazard} report: ${result.outcomeLabel}. Evidence ${result.evidenceBand}, illustrative score ${result.score}/100.`);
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
    document.querySelector('#report-form').scrollIntoView({ behavior: reducedMotion ? 'auto' : 'smooth', block: 'center' });
  });
  scenarioGrid.append(button);
}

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
  resultContent.hidden = true;
  resultEmpty.hidden = false;
  resultTitle.textContent = 'No report assessed yet';
  latencyTag.textContent = 'Logic time not measured';
  runButton.disabled = false;
  audit('Demo reset to the verified flood scenario. Session counts were kept.');
});

setForm(SCENARIOS[0].input, SCENARIOS[0].title);
scenarioGrid.querySelector('.scenario-card')?.setAttribute('aria-pressed', 'true');
