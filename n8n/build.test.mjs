import assert from 'node:assert/strict';
import { test } from 'node:test';
import { definitions } from './workflows.ts';

test('the visible brief uses one shared child workflow for three serial actions', () => {
  const [main, child] = definitions('live');
  for (const step of ['ingest', 'generate', 'publish']) {
    const action = main.nodes.find((node) => node.name === step);
    assert.equal(action.parameters.workflowId.value, child.id);
  }
  assert.equal(main.connections.ingest.main[0][0].node, 'generate');
  assert.equal(main.connections.generate.main[0][0].node, 'publish');
  assert.equal(child.nodes.filter((node) => node.parameters.resume === 'webhook').length, 3);
});

test('daily trigger and CLI share the same live action graph', () => {
  const [main] = definitions('scheduled');
  assert.equal(main.settings.timezone, 'Asia/Kolkata');
  const clock = main.nodes.find(n => n.type.endsWith('.scheduleTrigger'));
  assert.equal(clock.parameters.rule.interval[0].triggerAtHour, 8);
  assert.equal(main.connections[clock.name].main[0][0].node, 'Run identity');
  assert.equal(main.connections['Run from CLI'].main[0][0].node, 'Run identity');
});

test('scheduled, wake and manual inputs preserve the correct run identities', () => {
  const [main] = definitions('scheduled');
  const code = main.nodes.find(n => n.name === 'Run identity').parameters.jsCode;
  const run = new Function('$input', '$now', '$execution', code);
  const now = { setZone(zone) {
    assert.equal(zone, 'Asia/Kolkata');
    return { toISODate: () => '2026-12-29' };
  } };
  const identify = json => run({ first: () => ({ json }) }, now, { mode: 'production' })[0].json.run_id;
  const daily = 'daily-2026-12-29';
  assert.equal(identify({timestamp: '2026-12-29T08:00:00+05:30'}), daily);
  assert.equal(identify({body: {run_id: daily}}), daily);
  const manual = '12345678-1234-4123-8123-123456789abc';
  assert.equal(identify({body: {run_id: manual}}), manual);
  assert.throws(() => identify({body: {run_id: 'daily-2026-12-28'}}));
});

test('only live generation receives the extended callback wait', () => {
  for (const mode of ['scheduled', 'live']) {
    const [, child] = definitions(mode);
    const waits = child.nodes.filter(n => n.parameters.resume === 'webhook');
    for (const wait of waits) {
      const expression = wait.parameters.resumeAmount;
      const evaluate = new Function('$', 'return ' + expression.slice(3, -2));
      const timeout = step => evaluate(() => ({ first: () => ({ json: { step } }) }));
      assert.equal(timeout('generate'), 1800);
      assert.equal(timeout('ingest'), 600);
      assert.equal(timeout('publish'), 600);
    }
  }
  const [, sandbox] = definitions('sandbox', 12);
  assert.equal(sandbox.nodes.find(n => n.parameters.resume === 'webhook').parameters.resumeAmount, 12);
});
