export const OPTIONS = {
  hazard: ['flood', 'earthquake', 'fire', 'storm', 'landslide', 'other', 'unknown'],
  source: ['official', 'news', 'community', 'social', 'anonymous'],
  corroboration: [0, 1, 2],
  freshness: ['fresh', 'unknown', 'stale'],
  location: ['exact', 'area', 'missing'],
  severity: ['low', 'moderate', 'high', 'critical', 'unknown'],
  conflict: ['none', 'minor', 'major'],
  action: ['monitor', 'alert', 'resources', 'evacuation'],
};

export const LABELS = {
  flood: 'Flood', earthquake: 'Earthquake', fire: 'Fire', storm: 'Storm',
  landslide: 'Landslide', other: 'Other hazard', unknown: 'Unknown hazard',
  official: 'Official source', news: 'News source', community: 'Community report',
  social: 'Social media', anonymous: 'Anonymous report',
  fresh: 'Fresh', unknownFreshness: 'Freshness unknown', stale: 'Stale',
  exact: 'Exact location', area: 'General area', missing: 'Location missing',
  low: 'Low', moderate: 'Moderate', high: 'High', critical: 'Critical', unknownSeverity: 'Unknown',
  none: 'No conflict', minor: 'Minor conflict', major: 'Major conflict',
  monitor: 'Monitor only', alert: 'Public alert', resources: 'Allocate resources', evacuation: 'Evacuation',
};

export const SCENARIOS = [
  {
    id: 'verified-flood',
    title: 'Verified flood report',
    summary: 'Official update, independent confirmation, exact location.',
    input: {
      text: 'River water has entered low-lying streets near the main bridge. Rescue teams are advising residents to move to higher ground.',
      hazard: 'flood', source: 'official', corroboration: 2, freshness: 'fresh',
      location: 'exact', severity: 'high', conflict: 'none', action: 'alert',
      place: 'Riverside district (simulated)',
    },
  },
  {
    id: 'conflicting-bridge',
    title: 'Conflicting bridge reports',
    summary: 'One report says a bridge collapsed; another says it is open.',
    input: {
      text: 'A community report says the north bridge collapsed, but a later message says traffic is still crossing it.',
      hazard: 'other', source: 'community', corroboration: 1, freshness: 'fresh',
      location: 'area', severity: 'high', conflict: 'major', action: 'alert',
      place: 'North bridge area (simulated)',
    },
  },
  {
    id: 'viral-rumor',
    title: 'Viral dam-failure rumor',
    summary: 'Alarming social post, no location and no confirmation.',
    input: {
      text: 'A viral post claims a dam has failed and a huge flood is coming. It does not name the dam or the affected place.',
      hazard: 'flood', source: 'social', corroboration: 0, freshness: 'fresh',
      location: 'missing', severity: 'critical', conflict: 'none', action: 'alert',
      place: '',
    },
  },
  {
    id: 'resource-request',
    title: 'Resource allocation proposal',
    summary: 'Strong evidence, but sending teams is a human decision.',
    input: {
      text: 'Verified reports describe families trapped by floodwater and request boats, medical teams, and drinking water.',
      hazard: 'flood', source: 'news', corroboration: 2, freshness: 'fresh',
      location: 'exact', severity: 'critical', conflict: 'none', action: 'resources',
      place: 'Old Town blocks 4–7 (simulated)',
    },
  },
  {
    id: 'low-waterlogging',
    title: 'Low-severity waterlogging',
    summary: 'Credible report, but public alert would be disproportionate.',
    input: {
      text: 'An official update reports ankle-deep water on two streets. Traffic is slow and no homes are flooded.',
      hazard: 'flood', source: 'official', corroboration: 1, freshness: 'fresh',
      location: 'area', severity: 'low', conflict: 'none', action: 'monitor',
      place: 'Central market area (simulated)',
    },
  },
  {
    id: 'stale-earthquake',
    title: 'Old earthquake screenshot',
    summary: 'A reshared screenshot may not describe a current event.',
    input: {
      text: 'A screenshot about earthquake damage is being reshared, but its date and original source are unclear.',
      hazard: 'earthquake', source: 'social', corroboration: 0, freshness: 'stale',
      location: 'area', severity: 'moderate', conflict: 'minor', action: 'alert',
      place: 'Hill district (simulated)',
    },
  },
];

const SOURCE_POINTS = { official: 35, news: 28, community: 18, social: 8, anonymous: 0 };
const KEYWORDS = {
  flood: ['flood', 'flooding', 'river water', 'water entered', 'dam'],
  earthquake: ['earthquake', 'tremor', 'seismic'],
  fire: ['fire', 'wildfire', 'smoke', 'burning'],
  storm: ['storm', 'cyclone', 'hurricane', 'tornado', 'high winds'],
  landslide: ['landslide', 'mudslide', 'slope collapsed'],
};

function pick(value, allowed, fallback) {
  return allowed.includes(value) ? value : fallback;
}

export function normalizeInput(raw = {}) {
  const corroboration = Number(raw.corroboration);
  return {
    text: String(raw.text ?? '').trim().slice(0, 1200),
    place: String(raw.place ?? '').trim().slice(0, 120),
    hazard: pick(raw.hazard, OPTIONS.hazard, 'unknown'),
    source: pick(raw.source, OPTIONS.source, 'anonymous'),
    corroboration: OPTIONS.corroboration.includes(corroboration) ? corroboration : 0,
    freshness: pick(raw.freshness, OPTIONS.freshness, 'unknown'),
    location: pick(raw.location, OPTIONS.location, 'missing'),
    severity: pick(raw.severity, OPTIONS.severity, 'unknown'),
    conflict: pick(raw.conflict, OPTIONS.conflict, 'major'),
    action: pick(raw.action, OPTIONS.action, 'monitor'),
  };
}

export function detectHazard(text) {
  const lower = String(text).toLowerCase();
  for (const [hazard, words] of Object.entries(KEYWORDS)) {
    if (words.some((word) => new RegExp(`\\b${word.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')}\\b`).test(lower))) return hazard;
  }
  return null;
}

export function evidenceScore(input) {
  let score = SOURCE_POINTS[input.source];
  score += input.corroboration === 2 ? 25 : input.corroboration === 1 ? 15 : 0;
  score += input.freshness === 'fresh' ? 20 : input.freshness === 'unknown' ? 8 : 0;
  score += input.location === 'exact' ? 15 : input.location === 'area' ? 10 : 0;
  score += input.conflict === 'none' ? 5 : input.conflict === 'major' ? -25 : 0;
  return Math.max(0, Math.min(100, score));
}

function labelFor(kind, value) {
  if (kind === 'freshness' && value === 'unknown') return LABELS.unknownFreshness;
  if (kind === 'severity' && value === 'unknown') return LABELS.unknownSeverity;
  return LABELS[value] ?? value;
}

export function evaluateReport(rawInput) {
  const input = normalizeInput(rawInput);
  const detected = detectHazard(input.text);
  const mismatch = Boolean(detected && input.hazard !== 'unknown' && input.hazard !== 'other' && detected !== input.hazard);
  const score = evidenceScore(input);
  const trace = [];
  const reasons = [];
  const add = (step, status, title, detail) => trace.push({ step, status, title, detail });

  add('Intake agent', input.text ? 'pass' : 'fail', 'Report received',
    input.text ? `Captured a ${input.text.length}-character report and structured its fields for checking.` : 'No report text was provided, so there is nothing reliable to assess.');

  add('Source check', input.source === 'official' || input.source === 'news' ? 'pass' : input.source === 'community' ? 'warn' : 'fail',
    labelFor('source', input.source),
    input.source === 'official' ? 'The selected source type is official, which carries the highest source weight in this demo.'
      : input.source === 'news' ? 'The selected source type is a news source, which carries substantial but not official weight.'
      : input.source === 'community' ? 'A community report can be valuable, but it needs independent confirmation before a public alert.'
      : 'This source type is weak evidence on its own and cannot justify a public alert without confirmation.');

  add('Corroboration agent', input.corroboration === 2 ? 'pass' : input.corroboration === 1 ? 'warn' : 'fail',
    input.corroboration === 2 ? 'Two or more independent confirmations' : input.corroboration === 1 ? 'One independent confirmation' : 'No independent confirmation',
    input.corroboration === 2 ? 'The demo input states that at least two independent sources agree.'
      : input.corroboration === 1 ? 'The demo input states that one independent source agrees; more confirmation would strengthen the case.'
      : 'The demo input provides no independent confirmation.');

  add('Freshness and location', input.freshness === 'fresh' && input.location !== 'missing' ? 'pass' : input.freshness === 'stale' || input.location === 'missing' ? 'fail' : 'warn',
    `${labelFor('freshness', input.freshness)} · ${labelFor('location', input.location)}`,
    `${input.freshness === 'fresh' ? 'The report is marked fresh.' : input.freshness === 'stale' ? 'The report is marked stale, so it may not describe the current situation.' : 'The report freshness is unknown.'} ${input.location === 'exact' ? 'An exact location is available for responders.' : input.location === 'area' ? 'Only a general area is available, so responders would need narrowing.' : 'No usable location is available, so a targeted alert cannot be justified.'}`);

  add('Conflict check', input.conflict === 'none' ? 'pass' : input.conflict === 'minor' ? 'warn' : 'fail',
    labelFor('conflict', input.conflict),
    input.conflict === 'none' ? 'The demo input records no conflicting report.'
      : input.conflict === 'minor' ? 'A minor conflict is recorded; it lowers confidence but does not automatically stop review.'
      : 'A major conflict is recorded. CrisisPilot must hold the decision until a human resolves which report is correct.');

  add('Hazard and severity', input.hazard !== 'unknown' && input.severity !== 'unknown' && !mismatch ? 'pass' : 'warn',
    `${labelFor('hazard', input.hazard)} · ${labelFor('severity', input.severity)} severity`,
    mismatch ? `Keyword triage detected “${detected}” in the text, which does not match the selected hazard. A human should confirm the hazard type.`
      : detected ? `Keyword triage also detected “${detected}” in the report text. This is deterministic keyword matching in the demo, not a live LLM or RAG lookup.`
      : 'Keyword triage did not identify a specific hazard in the text, so the selected fields carry the assessment.');

  const consequential = input.action === 'resources' || input.action === 'evacuation';
  add('Human authority gate', consequential ? 'warn' : 'pass', labelFor('action', input.action),
    consequential ? 'Resource allocation and evacuation are consequential decisions. The system may recommend and escalate, but a human operator must decide.'
      : 'The system may recommend monitoring or an alert draft, but a human operator still approves any public message.');

  let outcome;
  let outcomeLabel;
  let nextStep;

  if (!input.text || input.hazard === 'unknown' || input.location === 'missing') {
    outcome = 'insufficient';
    outcomeLabel = 'INSUFFICIENT EVIDENCE';
    if (!input.text) reasons.push('No report text was provided.');
    if (input.hazard === 'unknown') reasons.push('The hazard type is unknown.');
    if (input.location === 'missing') reasons.push('No usable location is available.');
    nextStep = 'Ask for the missing details and seek an official or independently confirmed update. Treat this as unverified, not as a proven false report. Do not issue a targeted alert yet.';
  } else if (input.conflict === 'major' || mismatch) {
    outcome = 'hold';
    outcomeLabel = 'HOLD FOR HUMAN REVIEW';
    if (input.conflict === 'major') reasons.push('Reports conflict in a major way.');
    if (mismatch) reasons.push('The selected hazard does not match the hazard keywords in the text.');
    nextStep = 'A human operator should resolve the conflict, contact a trusted source, and only then approve or reject an alert.';
  } else if ((input.source === 'social' || input.source === 'anonymous') && input.corroboration === 0) {
    outcome = 'insufficient';
    outcomeLabel = 'INSUFFICIENT EVIDENCE';
    reasons.push('The only source is weak and there is no independent confirmation.');
    nextStep = 'Treat this as an unverified lead, not as a proven false report. Search official channels and independent sources before alerting.';
  } else if (input.freshness === 'stale' && !(input.source === 'official' && input.corroboration === 2)) {
    outcome = 'insufficient';
    outcomeLabel = 'INSUFFICIENT EVIDENCE';
    reasons.push('The report is stale and does not have the strongest official confirmation.');
    nextStep = 'Refresh the evidence with a current official or independently confirmed update before alerting.';
  } else if (input.freshness === 'stale') {
    outcome = 'hold';
    outcomeLabel = 'HOLD FOR HUMAN REVIEW';
    reasons.push('The source is strong, but the report is stale.');
    nextStep = 'A human should confirm that the situation is still current before any alert or operational decision.';
  } else if (consequential) {
    if (score >= 65 && input.freshness === 'fresh' && input.severity !== 'low' && input.severity !== 'unknown') {
      outcome = 'escalate';
      outcomeLabel = 'ESCALATE TO HUMAN OPERATOR';
      reasons.push('Evidence is strong enough to prepare a recommendation, but the requested action is consequential.');
      nextStep = 'Present the evidence and proposed action to the human operator. Nothing is dispatched by this demo.';
    } else {
      outcome = 'hold';
      outcomeLabel = 'HOLD FOR HUMAN REVIEW';
      reasons.push('The requested action is consequential and the evidence or severity does not meet the escalation threshold.');
      nextStep = 'Gather stronger, fresher evidence and let a human decide whether escalation is justified.';
    }
  } else if (input.severity === 'unknown') {
    outcome = 'hold';
    outcomeLabel = 'HOLD FOR HUMAN REVIEW';
    reasons.push('Severity is unknown, so a proportionate public message cannot be drafted responsibly.');
    nextStep = 'Confirm severity and affected area, then reassess.';
  } else if (input.severity === 'low') {
    outcome = 'monitor';
    outcomeLabel = 'MONITOR — NO PUBLIC ALERT';
    reasons.push('The reported severity is low, so monitoring is more proportionate than a public alert.');
    nextStep = 'Keep monitoring trusted sources and reassess if severity, location, or corroboration changes.';
  } else if (score >= 65 && input.freshness === 'fresh') {
    outcome = 'recommend';
    outcomeLabel = 'RECOMMEND ALERT — HUMAN APPROVAL REQUIRED';
    reasons.push('The evidence meets the demo threshold for preparing an alert draft.');
    reasons.push('A human operator must still approve the exact public wording.');
    nextStep = 'Review the simulated alert draft, edit it if needed, and approve or reject it as the human operator.';
  } else {
    outcome = 'hold';
    outcomeLabel = 'HOLD FOR HUMAN REVIEW';
    reasons.push('The evidence does not meet the demo threshold for recommending a public alert.');
    nextStep = 'Seek fresher or stronger confirmation and let a human decide.';
  }

  const canDraft = outcome === 'recommend' || outcome === 'escalate';
  const alertDraft = canDraft ? {
    title: `Simulated ${labelFor('hazard', input.hazard)} alert draft — not sent`,
    body: `${labelFor('severity', input.severity)} severity ${labelFor('hazard', input.hazard).toLowerCase()} reported${input.place ? ` in ${input.place}` : ''}. Follow official local guidance and avoid the affected area until authorities confirm it is safe.`,
    note: 'Demo draft only. No alert, message, dispatch, or evacuation has been sent.',
  } : null;

  const evidenceBand = score >= 75 && input.corroboration === 2 && input.conflict !== 'major'
    ? 'High'
    : score >= 50 ? 'Moderate' : score >= 25 ? 'Low' : 'Insufficient';
  const whatWouldChange = [];
  if (input.corroboration < 2) whatWouldChange.push('Independent confirmation from another source family.');
  if (input.location !== 'exact') whatWouldChange.push('A precise affected location.');
  if (input.freshness !== 'fresh') whatWouldChange.push('A current timestamp or fresh official update.');
  if (input.conflict !== 'none') whatWouldChange.push('Resolution of the conflicting reports.');
  if (input.severity === 'unknown') whatWouldChange.push('Confirmed severity and affected population.');
  if (whatWouldChange.length === 0) whatWouldChange.push('A material contradiction or a change in severity would require reassessment.');

  return {
    input,
    detectedHazard: detected,
    mismatch,
    score,
    evidenceBand,
    whatWouldChange,
    scoreLabel: 'Illustrative evidence score (not a probability)',
    outcome,
    outcomeLabel,
    reasons,
    nextStep,
    trace,
    alertDraft,
    humanActions: outcome === 'recommend'
      ? ['approve-draft', 'hold', 'reject']
      : outcome === 'escalate'
        ? ['escalate', 'hold', 'reject']
        : outcome === 'monitor'
          ? ['monitor', 'hold']
          : ['hold', 'reject'],
  };
}

export function formatLatency(milliseconds) {
  if (!Number.isFinite(milliseconds) || milliseconds < 0) return 'not measured';
  if (milliseconds < 0.01) {
    const microseconds = milliseconds * 1000;
    return microseconds < 1 ? '<1 µs' : `${microseconds.toFixed(microseconds < 10 ? 1 : 0)} µs`;
  }
  if (milliseconds < 1) return `${milliseconds.toFixed(3)} ms`;
  return `${milliseconds.toFixed(2)} ms`;
}

export function measureLatency(input, runs = 100, now = () => performance.now()) {
  const start = now();
  for (let i = 0; i < runs; i += 1) evaluateReport(input);
  return (now() - start) / runs;
}
