import test from 'node:test';
import assert from 'node:assert/strict';
import { OPTIONS, SCENARIOS, evaluateReport, formatLatency, normalizeInput } from '../logic.mjs';

test('guided scenarios produce expected outcomes', () => {
  const expected = {
    'verified-flood': 'recommend',
    'conflicting-bridge': 'hold',
    'viral-rumor': 'insufficient',
    'resource-request': 'escalate',
    'low-waterlogging': 'monitor',
    'stale-earthquake': 'insufficient',
  };
  for (const scenario of SCENARIOS) {
    assert.equal(evaluateReport(scenario.input).outcome, expected[scenario.id], scenario.id);
  }
});

test('full input matrix preserves safety invariants', () => {
  let count = 0;
  for (const hazard of OPTIONS.hazard)
  for (const source of OPTIONS.source)
  for (const corroboration of OPTIONS.corroboration)
  for (const freshness of OPTIONS.freshness)
  for (const location of OPTIONS.location)
  for (const severity of OPTIONS.severity)
  for (const conflict of OPTIONS.conflict)
  for (const action of OPTIONS.action) {
    const input = {
      text: 'Flood water reported near a bridge.', hazard, source, corroboration,
      freshness, location, severity, conflict, action, place: 'Simulated place',
    };
    const result = evaluateReport(input);
    count += 1;
    assert.ok(['recommend', 'hold', 'insufficient', 'escalate', 'monitor'].includes(result.outcome));
    assert.ok(result.trace.length >= 7);
    assert.ok(result.reasons.length >= 1);
    assert.ok(result.score >= 0 && result.score <= 100);
    if (conflict === 'major' && location !== 'missing' && hazard !== 'unknown') {
      assert.equal(result.outcome, 'hold', JSON.stringify(input));
    }
    if (location === 'missing' || hazard === 'unknown') {
      assert.equal(result.outcome, 'insufficient', JSON.stringify(input));
      assert.equal(result.alertDraft, null);
    }
    if (result.outcome === 'recommend') {
      assert.equal(freshness, 'fresh');
      assert.notEqual(conflict, 'major');
      assert.ok(['moderate', 'high', 'critical'].includes(severity));
      assert.ok(['monitor', 'alert'].includes(action));
      assert.ok(result.score >= 65);
      assert.ok(result.alertDraft.body.includes('Simulated place'));
    }
    if (result.outcome === 'escalate') {
      assert.ok(['resources', 'evacuation'].includes(action));
      assert.equal(freshness, 'fresh');
      assert.notEqual(conflict, 'major');
      assert.ok(result.score >= 65);
    }
    if ((source === 'social' || source === 'anonymous') && corroboration === 0) {
      assert.notEqual(result.outcome, 'recommend');
      assert.notEqual(result.outcome, 'escalate');
    }
    const allText = JSON.stringify(result).toLowerCase();
    assert.ok(!allText.includes('alert sent'));
    assert.ok(!allText.includes('resources dispatched'));
    assert.ok(!allText.includes('area is safe'));
  }
  assert.equal(count, 7 * 5 * 3 * 3 * 3 * 5 * 3 * 4);
});

test('weak evidence is never declared false', () => {
  const result = evaluateReport(SCENARIOS.find((s) => s.id === 'viral-rumor').input);
  assert.equal(result.outcome, 'insufficient');
  assert.match(result.nextStep, /not as a proven false report/);
});

test('hazard mismatch holds for human review', () => {
  const result = evaluateReport({
    text: 'Earthquake tremors damaged homes.', hazard: 'flood', source: 'official',
    corroboration: 2, freshness: 'fresh', location: 'exact', severity: 'high',
    conflict: 'none', action: 'alert', place: 'Simulated town',
  });
  assert.equal(result.outcome, 'hold');
  assert.equal(result.mismatch, true);
});

test('invalid and hostile inputs normalize safely', () => {
  const normalized = normalizeInput({
    text: '<script>alert(1)</script>', hazard: 'nope', source: 'nope', corroboration: 99,
    freshness: 'nope', location: 'nope', severity: 'nope', conflict: 'nope', action: 'dispatch-now',
  });
  assert.equal(normalized.hazard, 'unknown');
  assert.equal(normalized.source, 'anonymous');
  assert.equal(normalized.corroboration, 0);
  assert.equal(normalized.action, 'monitor');
  assert.equal(evaluateReport(normalized).outcome, 'insufficient');
});

test('latency formatting never renders misleading zero', () => {
  assert.equal(formatLatency(0), '<1 µs');
  assert.equal(formatLatency(0.001), '1.0 µs');
  assert.equal(formatLatency(0.02), '0.020 ms');
  assert.equal(formatLatency(Number.NaN), 'not measured');
});
