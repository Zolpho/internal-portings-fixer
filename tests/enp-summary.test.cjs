const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const html = fs.readFileSync(path.join(__dirname, '../static/index.html'), 'utf8');
const ctx = vm.createContext({});
vm.runInContext(html.match(/<script>([\s\S]*?)<\/script>/)[1], ctx);
const before = {routing: 'Porta Talk', system_id: 1, nprn: 98019,
  reservation_tstamp: '2025-06-09T18:30:19.038351'};
const planned = {system_id: 500, nprn: 98067, reservation_tstamp: '2050-01-01T00:00:00'};
const base = {expanded_targets: ['0445208800'], expanded_dns: ['41445208800'],
  enp_target: 'NXP1', dry_run: false, verified: true, planned_changes: planned,
  missing_dns: [], enp_results: [{dn: '41445208800', before,
    after: {...planned, routing: 'NXP1'}}]};
const explain = data => ctx.explainResult('fix/enp', data);

test('live summary reports actual before and verified after routing and exact timestamps', () => {
  const summary = explain(base);
  const text = summary.lines.join('\n');
  assert.equal(summary.tone, 'success');
  assert.match(text, /41445208800.*Porta Talk/);
  assert.match(text, /2025-06-09 18:30:19.038351/);
  assert.match(text, /After the change, number 41445208800.*NXP1/);
  assert.match(text, /system_id: 500, nprn: 98067/);
  assert.match(text, /2050-01-01 00:00:00/);
  assert.match(text, /confirmed by reading the ENP record again/);
});

test('NXP2 readback is shown with its corrected system and nprn', () => {
  const data = {...base, enp_target: 'NXP2', enp_results: [{dn: '41445208800', before,
    after: {...planned, routing: 'NXP2', system_id: 510, nprn: 98019}}]};
  assert.match(explain(data).lines.join(' '), /NXP2 \(system_id: 510, nprn: 98019\)/);
});

test('Talk is selectable and produces a confirmed Porta Talk summary', () => {
  assert.match(html, /<option value="Talk">Talk<\/option>/);
  const talkPlan = {...planned, system_id: 1, nprn: 98019, product_id: 1};
  const data = {...base, enp_target: 'Talk', planned_changes: talkPlan,
    enp_results: [{dn: '41445208800', before: {...before, routing: 'NXP1', system_id: 500, nprn: 98067},
      after: {...talkPlan, routing: 'Porta Talk'}}]};
  const summary = explain(data);
  assert.equal(summary.tone, 'success');
  assert.match(summary.lines.join(' '), /After the change, number 41445208800.*Porta Talk \(system_id: 1, nprn: 98019\)/);
});

test('Talk dry run describes the proposed destination without claiming a change', () => {
  const data = {...base, enp_target: 'Talk', dry_run: true, verified: false,
    planned_changes: {...planned, system_id: 1, nprn: 98019, product_id: 1},
    enp_results: [{dn: '41445208800', before, after: null}]};
  const summary = explain(data);
  assert.equal(summary.tone, 'warning');
  assert.match(summary.lines.join(' '), /Proposed routing for 41445208800: Talk \(system_id: 1, nprn: 98019\)/);
  assert.match(summary.lines.join(' '), /no changes were made/);
  assert.doesNotMatch(summary.lines.join(' '), /After the change/);
});

test('dry run displays current state and proposed values without claiming an update', () => {
  const summary = explain({...base, dry_run: true, verified: false,
    enp_results: [{dn: '41445208800', before, after: null}]});
  const text = summary.lines.join(' ');
  assert.equal(summary.tone, 'warning');
  assert.match(text, /no changes were made/);
  assert.match(text, /Current ENP routing: Porta Talk/);
  assert.match(text, /Proposed routing for 41445208800: NXP1/);
  assert.doesNotMatch(text, /After the change|confirmed by reading|does not check whether/);
});

test('unknown and unassigned routing preserve raw values and missing dates', () => {
  for (const [routing, system_id, nprn] of [
    ['Not assigned', null, null], ['Inbound calls blocked', 999, 98019],
    ['Unrecognized routing', 510, 98067],
  ]) {
    const text = ctx.describeEnpStatus({routing, system_id, nprn, reservation_tstamp: null});
    assert.ok(text.includes(routing));
    assert.match(text, /Reservation timestamp: not set/);
    if (system_id === null) assert.match(text, /system_id: not set/);
  }
});

test('missing and partially found numbers are explicit warnings', () => {
  for (const dry_run of [true, false]) {
    const data = {...base, dry_run, missing_dns: ['41445208801']};
    assert.equal(explain(data).tone, 'warning');
    assert.match(explain(data).lines.join(' '), /Not found in ENP: 41445208801/);
    const empty = {...data, enp_results: [], missing_dns: ['41445208800']};
    assert.match(explain(empty).lines.join(' '), /No change (would be|was) made/);
    assert.doesNotMatch(explain(empty).lines.join(' '), /is routed in ENP to/);
  }
});

test('unverified and legacy responses cannot generate a success explanation', () => {
  assert.throws(() => explain({...base, verified: false}));
  assert.throws(() => explain({...base, enp_results: undefined}));
  assert.throws(() => explain({...base, enp_results: [{dn: '41445208800', before, after: null}]}));
});

test('routing cache and dispatcher result summaries are preserved', () => {
  const common = {expanded_targets: ['0445208800'], dry_run: false};
  assert.match(ctx.explainResult('fix/nprn', {...common, deleted_counts: [1]}).lines.join(' '), /1 routing cache/);
  assert.match(ctx.explainResult('fix/disp', {...common, deleted_count: 2}).lines.join(' '), /2 dispatcher provisioning/);
});
