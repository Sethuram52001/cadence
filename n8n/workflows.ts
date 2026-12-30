import { node, trigger, workflow } from '@n8n/workflow-sdk';

const liveInput = `
const id = $input.first().json.body?.run_id;
if ($execution.mode !== 'production' || typeof id !== 'string' ||
    !/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i.test(id)) {
  throw new Error('Start a live run through the Cadence CLI.');
}
return [{ json: { run_id: id, scenario: 'live' } }];`;

const weeklyInput = `
const event = $input.first().json;
const local = $now.setZone('Asia/Kolkata');
if ($execution.mode === 'production' && local.weekday === 6 &&
    event.body?.run_id === 'weekly-' + local.toISODate()) {
  return [{ json: { run_id: event.body.run_id, scenario: 'live' } }];
}
` + liveInput;

const scheduledInput = `
const event = $input.first().json;
const daily = 'daily-' + $now.setZone('Asia/Kolkata').toISODate();
if ($execution.mode === 'production' && (event.timestamp || event.body?.run_id === daily)) {
  return [{ json: { run_id: daily, scenario: 'live' } }];
}
` + liveInput;

function condition(name: string, status: string, position: [number, number]) {
  return node({ type: 'n8n-nodes-base.if', version: 2.3, config: { name, position,
    parameters: { conditions: {
      options: { caseSensitive: true, typeValidation: 'strict', version: 3 },
      conditions: [{ id: name, leftValue: '={{ $json.status }}', rightValue: status,
        operator: { type: 'string', operation: 'equals' } }],
      combinator: 'and',
    } },
  } });
}

export function definitions(mode: 'scheduled' | 'weekly' | 'live' | 'sandbox', sandboxWait = 10) {
  const scheduled = mode === 'scheduled';
  const weekly = mode === 'weekly';
  const live = scheduled || weekly || mode === 'live';
  if (!live && mode !== 'sandbox') throw new Error('Unknown workflow mode');
  const waitSeconds = live ? 600 : sandboxWait;
  if (!Number.isInteger(waitSeconds) || waitSeconds < 1 || waitSeconds > 900) {
    throw new Error('CADENCE_TRIAL_WAIT_SECONDS must be an integer between 1 and 900');
  }
  const mainId = weekly ? 'cadenceWeeklyMain' : live ? 'cadenceLiveMain' : 'cadenceProtoMain';
  const stepId = live ? 'cadenceLiveStep' : 'cadenceProtoStep';
  const title = live ? 'Cadence Daily Technology Brief' : 'Cadence Prototype';
  const schema = live ? 'cadence.' : '';
  const postgres = live
    ? { id: 'cadenceLivePg', name: 'Cadence Supabase Queue' }
    : { id: 'cadenceProtoPg', name: 'Cadence Prototype Postgres' };
  const credential = (name: string, parameters: Record<string, unknown>, position: [number, number],
    alwaysOutputData = false) =>
    node({ type: 'n8n-nodes-base.postgres', version: 2.6,
      config: { name, parameters, credentials: { postgres }, position,
        ...(alwaysOutputData ? { alwaysOutputData: true } : {}) } });
  const main = workflow(mainId, weekly ? 'Cadence Weekly Engineering Reads' : title);
  const webhook = trigger({ type: 'n8n-nodes-base.webhook', version: 2,
    config: { name: live ? 'Run from CLI' : 'Trigger smoke case', position: [0, live ? 100 : 220],
      webhookId: weekly ? 'cadenceWeeklyHook' : live ? 'cadenceLiveHook' : 'cadenceProtoHook',
      parameters: { httpMethod: 'POST', path: weekly ? 'cadence-weekly' : live ? 'cadence-live' : 'cadence-prototype',
        responseMode: 'onReceived' } } });
  const input = node({ type: 'n8n-nodes-base.code', version: 2, config: {
    name: 'Run identity', position: [240, 100],
    parameters: { jsCode: scheduled ? scheduledInput : weekly ? weeklyInput : live ? liveInput :
      'return [{json:{run_id:String($execution.id),scenario:$input.first().json.body?.scenario ?? "normal"}}];' },
  } });
  if (scheduled) {
    const clock = trigger({ type: 'n8n-nodes-base.scheduleTrigger', version: 1.2,
      config: { name: 'Daily at 08:00 IST', position: [0, -100],
        parameters: { rule: { interval: [{ field: 'days', daysInterval: 1,
          triggerAtHour: 8, triggerAtMinute: 0 }] } } } });
    main.connect(clock, 0, input, 0);
  } else if (!live) {
    const manual = trigger({ type: 'n8n-nodes-base.manualTrigger', version: 1,
      config: { name: 'Run in editor', position: [0, 0] } });
    main.connect(manual, 0, input, 0);
  }
  main.connect(webhook, 0, input, 0);
  let previous = input;
  for (const [index, action] of ['ingest', 'generate', 'publish'].entries()) {
    const call = node({ type: 'n8n-nodes-base.executeWorkflow', version: 1.3, config: {
      name: action, position: [480 + index * 240, 100],
      parameters: { source: 'database', workflowId: { __rl: true, mode: 'id', value: stepId },
        workflowInputs: { mappingMode: 'defineBelow', value: {
          run_id: '={{ $("Run identity").first().json.run_id }}',
          scenario: '={{ $("Run identity").first().json.scenario }}',
          step: action,
        }, schema: ['run_id', 'scenario', 'step'].map((id) => ({
          id, displayName: id, type: 'string', display: true, required: true,
        })) },
        options: { waitForSubWorkflow: true } },
    } });
    main.connect(previous, 0, call, 0);
    previous = call;
  }

  const child = workflow(stepId, live ? 'Cadence Brief Action' : title + ' Action');
  const start = trigger({ type: 'n8n-nodes-base.executeWorkflowTrigger', version: 1.1,
    config: { name: 'Action input', position: [0, 100], parameters: {
      inputSource: 'workflowInputs', workflowInputs: {
        values: ['run_id', 'scenario', 'step'].map((name) => ({ name, type: 'string' })),
      },
    } } });
  const done = node({ type: 'n8n-nodes-base.noOp', version: 1,
    config: { name: 'Return saved outcome', position: [2320, 0] } });
  const fail = node({ type: 'n8n-nodes-base.stopAndError', version: 1,
    config: { name: 'Action needs review', position: [2320, 500], parameters: {
      errorMessage: '={{ $json.status === undefined ? "Action result is missing" : "Action " + $json.step + " attempt " + $json.attempt + " ended as " + $json.status }}',
    } } });
  const original = '$("Action input").first().json';
  let entry = start;
  for (const attempt of [1, 2, 3]) {
    const x = 240 + (attempt - 1) * 660;
    const y = 100 + (attempt - 1) * 140;
    const ids = `${original}.run_id, ${original}.step, ${attempt}`;
    const enqueue = credential(`Enqueue attempt ${attempt}`, {
      operation: 'executeQuery', query: `SELECT * FROM ${schema}enqueue_step($1,$2,$3,$4,$5)`,
      options: { queryReplacement: `={{ [${ids}, ${original}.scenario, $execution.resumeUrl.replace(/(\\?|$)/, "/attempt-${attempt}$1")] }}` },
    }, [x, y]);
    const wait = node({ type: 'n8n-nodes-base.wait', version: 1.1, config: {
      name: `Await attempt ${attempt}`, position: [x + 140, y], webhookId: `cadence-wait-${attempt}`,
      parameters: { resume: 'webhook', httpMethod: 'POST', limitWaitTime: true,
        limitType: 'afterTimeInterval',
        resumeAmount: live ? `={{ ${original}.step === "generate" ? 1800 : ${waitSeconds} }}` : waitSeconds,
        resumeUnit: 'seconds',
        options: { webhookSuffix: `attempt-${attempt}` } },
    } });
    const result = credential(`Read attempt ${attempt}`, {
      operation: 'executeQuery', query: `SELECT * FROM ${schema}step_result($1,$2,$3)`,
      options: { queryReplacement: `={{ [${ids}] }}` },
    }, [x + 280, y], true);
    const success = condition(`Succeeded ${attempt}?`, 'succeeded', [x + 420, y]);
    child.connect(entry, 0, enqueue, 0).connect(enqueue, 0, wait, 0)
      .connect(wait, 0, result, 0).connect(result, 0, success, 0)
      .connect(success, 0, done, 0);
    if (attempt === 3) {
      child.connect(success, 1, fail, 0);
      continue;
    }
    const retry = condition(`Retryable ${attempt}?`, 'transient', [x + 520, y + 100]);
    const delay = node({ type: 'n8n-nodes-base.wait', version: 1.1, config: {
      name: `Backoff ${attempt}`, position: [x + 600, y + 180],
      parameters: { resume: 'timeInterval', amount: 2 ** (attempt - 1), unit: 'seconds' },
    } });
    child.connect(success, 1, retry, 0).connect(retry, 1, fail, 0).connect(retry, 0, delay, 0);
    entry = delay;
  }
  const toJson = (builder: ReturnType<typeof workflow>, id: string) =>
    ({ ...builder.toJSON(), id, settings: { executionOrder: 'v1' }, active: false });
  const parent = toJson(main, mainId);
  if (scheduled) Object.assign(parent.settings, { timezone: 'Asia/Kolkata' });
  return [parent, toJson(child, stepId)];
}
