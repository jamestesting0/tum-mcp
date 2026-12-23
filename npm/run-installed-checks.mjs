import { spawn } from 'node:child_process';
import { existsSync } from 'node:fs';
import { release } from 'node:os';
import { fileURLToPath } from 'node:url';

if (!process.env.npm_execpath) {
  console.error('Run through npm run test:installed so npm_execpath is set.');
  process.exit(1);
}

const isWsl =
  process.platform === 'linux' &&
  (Boolean(process.env.WSL_DISTRO_NAME) || /microsoft|wsl/i.test(release()));
const wslColdCache =
  isWsl &&
  (!process.env.UV_PYTHON_INSTALL_DIR || !existsSync(process.env.UV_PYTHON_INSTALL_DIR));

const extraArgs = process.argv.slice(2);
const suites = [
  ['lifecycle', fileURLToPath(new URL('./package-consumer.mjs', import.meta.url))],
  ['consumer', fileURLToPath(new URL('./smoke-consumer.mjs', import.meta.url))],
  ['upgrade', fileURLToPath(new URL('./upgrade-consumer.mjs', import.meta.url))],
];

function pipeLines(stream, prefix, target) {
  let buffer = '';
  stream.setEncoding('utf8');
  stream.on('data', chunk => {
    buffer += chunk;
    const lines = buffer.split(/\r?\n/);
    buffer = lines.pop() ?? '';
    for (const line of lines) target.write(`${prefix}${line}\n`);
  });
  stream.on('end', () => {
    if (buffer) target.write(`${prefix}${buffer}\n`);
  });
}

function childEnv(name) {
  if (!isWsl) return process.env;
  const env = { ...process.env };
  // WSL1 LxCore hits ENOMEM if 3 parallel uv pip sync runs each spawn full install concurrency.
  env.UV_CONCURRENT_INSTALLS ??= '2';
  env.UV_CONCURRENT_DOWNLOADS ??= '4';
  env.UV_CONCURRENT_CACHE_READS ??= '2';
  if (wslColdCache) {
    // Unwarmed WSL1 LxFs can race when parallel uv processes extract into the same empty dir.
    for (const key of ['UV_CACHE_DIR', 'UV_PYTHON_INSTALL_DIR']) {
      if (env[key]) env[key] = `${env[key]}-${name}`;
    }
  }
  return env;
}

function runSuite(name, script) {
  const started = Date.now();
  return new Promise(resolve => {
    const child = spawn(process.execPath, [script, ...extraArgs], {
      env: childEnv(name),
      shell: false,
      stdio: ['ignore', 'pipe', 'pipe'],
    });
    const prefix = `[${name}] `;
    pipeLines(child.stdout, prefix, process.stdout);
    pipeLines(child.stderr, prefix, process.stderr);
    child.on('error', error => {
      const elapsed = (Date.now() - started) / 1000;
      process.stderr.write(`${prefix}spawn error after ${elapsed.toFixed(1)}s: ${error.message}\n`);
      resolve({ name, code: 1, elapsed });
    });
    child.on('close', (code, signal) => {
      const elapsed = (Date.now() - started) / 1000;
      const status = code ?? (signal ? 1 : 0);
      console.log(
        `${prefix}${status === 0 ? 'passed' : `failed (exit=${code ?? signal})`} in ${elapsed.toFixed(1)}s`,
      );
      resolve({ name, code: status, elapsed });
    });
  });
}

const wallStart = Date.now();
const results = await Promise.all(suites.map(([name, script]) => runSuite(name, script)));
const wall = (Date.now() - wallStart) / 1000;
const summary = results.map(r => `${r.name}=${r.elapsed.toFixed(1)}s`).join(', ');
console.log(`Installed checks summary: ${summary} (wall=${wall.toFixed(1)}s)`);
if (results.some(r => r.code !== 0)) {
  const failed = results.filter(r => r.code !== 0).map(r => r.name).join(', ');
  console.error(`Installed checks failed: ${failed}`);
  process.exit(1);
}
