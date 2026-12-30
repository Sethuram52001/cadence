import { mkdir, writeFile } from 'node:fs/promises';
import { join } from 'node:path';
import { definitions } from './workflows.ts';

const [destination, flag] = process.argv.slice(2);
if (!destination || process.argv.length !== 4 || !['--live', '--scheduled', '--weekly', '--sandbox'].includes(flag)) {
  throw new Error('Usage: npm run build -- OUTPUT_DIRECTORY (--live | --scheduled | --weekly | --sandbox)');
}
const [main, step] = definitions(flag.slice(2), Number(process.env.CADENCE_TRIAL_WAIT_SECONDS ?? 10));
await mkdir(destination, { recursive: true });
await Promise.all([['main.json', main], ['step.json', step]].map(([file, definition]) =>
  writeFile(join(destination, file), JSON.stringify(definition, null, 2) + '\n')));
