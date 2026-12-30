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

// Follow the emitted graph with scripted database results. Each webhook
// delivers a misleading body so the test also verifies the database is authoritative.
function runAction(statuses) {
  const [main, child] = definitions('scheduled');
  const input = { run_id: 'daily-2026-12-29', step: 'publish', scenario: 'live' };
  const resumeUrl = 'http://127.0.0.1:15680/webhook-waiting/42?signature=fake';
  const enqueued = [];
  const backoffs = [];
  let current = input;

  function value(expression) {
    return new Function('$', '$execution', '$json', 'return ' + expression.slice(3, -2))(
      () => ({ first: () => ({ json: input }) }), { resumeUrl }, current);
  }

  let name = 'Action input';
  for (let visited = 0; visited < child.nodes.length; visited++) {
    const node = child.nodes.find(n => n.name === name);
    const { parameters: params, type } = node;
    let port = 0;
    if (type.endsWith('.postgres')) {
      const values = value(params.options.queryReplacement);
      if (params.query.includes('enqueue_step')) {
        enqueued.push(values);
      } else {
        assert.deepEqual(values, [input.run_id, input.step, enqueued.length]);
        const status = statuses.shift();
        if (status === undefined && !node.alwaysOutputData) {
          return { result: 'stopped without outcome', enqueued, backoffs };
        }
        current = status === undefined ? {} : { ...input, attempt: enqueued.length, status };
      }
    } else if (type.endsWith('.wait')) {
      if (params.resume === 'timeInterval') {
        assert.equal(params.unit, 'seconds');
        backoffs.push(params.amount);
      } else {
        assert.equal(params.options.webhookSuffix, `attempt-${enqueued.length}`);
        current = { status: 'succeeded' };
      }
    } else if (type.endsWith('.if')) {
      const condition = params.conditions.conditions[0];
      assert.equal(condition.operator.operation, 'equals');
      port = value(condition.leftValue) === condition.rightValue ? 0 : 1;
    } else if (type.endsWith('.stopAndError')) {
      return { result: 'failed', message: value(params.errorMessage), enqueued, backoffs };
    } else if (type.endsWith('.noOp')) {
      assert.equal(main.nodes.find(n => n.name === input.step).parameters.options.waitForSubWorkflow, true);
      return { result: 'succeeded', enqueued, backoffs };
    }
    const connections = child.connections[name].main[port];
    assert.equal(connections.length, 1);
    name = connections[0].node;
  }
  assert.fail('Action did not reach a terminal node');
}

test('a persisted transient result retries the same run and action with a new callback', () => {
  const { result, enqueued, backoffs } = runAction(['transient', 'succeeded']);
  assert.equal(result, 'succeeded');
  assert.deepEqual(backoffs, [1]);
  assert.deepEqual(enqueued, [1, 2].map(attempt => [
    'daily-2026-12-29', 'publish', attempt, 'live',
    `http://127.0.0.1:15680/webhook-waiting/42/attempt-${attempt}?signature=fake`,
  ]));
});

test('three transient results exhaust the action retry allowance', () => {
  const { result, enqueued, backoffs, message } = runAction(['transient', 'transient', 'transient']);
  assert.equal(result, 'failed');
  assert.equal(message, 'Action publish attempt 3 ended as transient');
  assert.deepEqual(backoffs, [1, 2]);
  assert.deepEqual(enqueued.map(args => args[2]), [1, 2, 3]);
});

test('terminal, pending, or missing results do not retry or report success', () => {
  for (const status of ['contract', 'failed', 'queued', 'running', 'unexpected', undefined]) {
    const result = runAction([status]);
    assert.equal(result.result, 'failed', String(status));
    assert.equal(result.enqueued.length, 1, String(status));
    assert.deepEqual(result.backoffs, []);
    assert.match(result.message, new RegExp(status ?? 'missing'));
  }
});

test('weekly CLI starts a distinct Saturday occurrence on the same action workflow', () => {
  const [main, child] = definitions('weekly');
  const [, dailyChild] = definitions('scheduled');
  assert.equal(main.id, 'cadenceWeeklyMain');
  assert.equal(child.id, 'cadenceLiveStep');
  const graph = ({ nodes, ...definition }) => ({
    ...definition, nodes: nodes.map(({ id, ...node }) => node),
  });
  assert.deepEqual(graph(child), graph(dailyChild));
  const hook = main.nodes.find(n => n.type.endsWith('.webhook'));
  assert.equal(hook.parameters.path, 'cadence-weekly');
  for (const step of ['ingest', 'generate', 'publish']) {
    assert.equal(main.nodes.find(n => n.name === step).parameters.workflowId.value, child.id);
  }
  const code = main.nodes.find(n => n.name === 'Run identity').parameters.jsCode;
  const run = new Function('$input', '$now', '$execution', code);
  const identify = (run_id, weekday = 6) => run(
    { first: () => ({ json: { body: { run_id } } }) },
    { setZone: () => ({ weekday, toISODate: () => '2027-01-02' }) },
    { mode: 'production' },
  )[0].json.run_id;
  assert.equal(identify('weekly-2027-01-02'), 'weekly-2027-01-02');
  assert.throws(() => identify('weekly-2027-01-02', 5));
  assert.throws(() => identify('daily-2027-01-02'));
  assert.throws(() => identify('weekly-2026-12-26'));
});
