#!/usr/bin/env node
/**
 * `make dev` — the native local stack.
 *
 * Starts PostgreSQL (the local service), the four Python services and the web
 * dev server, prefixes their output, and shuts the lot down on Ctrl-C.
 *
 *   node scripts/dev.mjs              # everything
 *   node scripts/dev.mjs --down       # stop whatever is still running
 *   node scripts/dev.mjs --db-reset   # drop and recreate the database
 *   node scripts/dev.mjs --no-web     # backend only
 *
 * Why this exists rather than `docker compose up`: the development laptop has
 * 7.8 GB of RAM and no Docker. docs/adr/0002-local-toolchain.md has the
 * reasoning, and `make dev-docker` is still there for machines that do.
 *
 * Paper trading removed the signer, so there are three Python processes here and
 * no Unix sockets to serve: the engine reaches the venue's public endpoints
 * through fortitude_core.venues, and fills orders itself.
 *
 *   engine  - prices and order books in, the stop watcher, the reconciler
 *             (and restart recovery of open positions and their stops)
 *   worker  - the Postgres job queue: instrument sync, candles, funding, FX,
 *             the order-book sweep, news, summaries
 *   api     - auth, onboarding, the trade routes
 */

import { spawn, spawnSync } from 'node:child_process';
import { existsSync, readFileSync } from 'node:fs';
import { createConnection } from 'node:net';
import { dirname, join, resolve } from 'node:path';
import process from 'node:process';
import { fileURLToPath } from 'node:url';

const REPO = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const IS_WINDOWS = process.platform === 'win32';

const args = new Set(process.argv.slice(2));
const WANT_WEB = !args.has('--no-web');

// ---------------------------------------------------------------------------
// .env
// ---------------------------------------------------------------------------

/** Parse .env well enough for local dev: KEY=value, # comments, no expansion. */
function readEnvFile(path) {
  if (!existsSync(path)) return {};
  const out = {};
  for (const raw of readFileSync(path, 'utf8').split('\n')) {
    const line = raw.trim();
    if (!line || line.startsWith('#')) continue;
    const eq = line.indexOf('=');
    if (eq === -1) continue;
    const key = line.slice(0, eq).trim();
    let value = line.slice(eq + 1);
    // Strip an inline comment, but not a # inside quotes. Done before trimming,
    // because `.env.example` aligns its comments far to the right and
    // `GIT_SHA=                # set by the deploy` has an empty value, not a
    // value of "# set by the deploy".
    if (!/^\s*['"]/.test(value)) {
      const hash = value.search(/(^|\s)#/);
      if (hash !== -1) value = value.slice(0, hash);
    }
    value = value.trim().replace(/^(['"])(.*)\1$/, '$2');
    out[key] = value;
  }
  return out;
}

const dotenv = readEnvFile(join(REPO, '.env'));
const env = { ...dotenv, ...process.env };

const PG = {
  host: env.PGHOST ?? 'localhost',
  port: env.PGPORT ?? '5432',
  user: env.PGSUPERUSER ?? 'postgres',
  password: env.PGSUPERPASSWORD ?? 'dev_postgres_pw',
  database: env.PGDATABASE ?? 'fortitude',
};

// ---------------------------------------------------------------------------
// Output
// ---------------------------------------------------------------------------

const COLOURS = {
  postgres: '\u001b[35m',
  api: '\u001b[36m',
  engine: '\u001b[32m',
  worker: '\u001b[34m',
  web: '\u001b[95m',
  dev: '\u001b[90m',
};
const RESET = '\u001b[0m';

function say(who, message) {
  const colour = COLOURS[who] ?? '';
  for (const line of String(message).split('\n')) {
    if (line.trim()) process.stdout.write(`${colour}${who.padEnd(8)}${RESET} ${line}\n`);
  }
}

function die(message) {
  say('dev', message);
  process.exit(1);
}

// ---------------------------------------------------------------------------
// PostgreSQL
// ---------------------------------------------------------------------------

/** Where winget put psql, since it does not add it to PATH. */
function findPsql() {
  const onPath = spawnSync(IS_WINDOWS ? 'where' : 'which', ['psql'], { encoding: 'utf8' });
  if (onPath.status === 0) {
    const first = onPath.stdout.trim().split('\n')[0];
    if (first) return first.trim();
  }
  for (const version of ['18', '17', '16']) {
    const guess = `C:\\Program Files\\PostgreSQL\\${version}\\bin\\psql.exe`;
    if (existsSync(guess)) return guess;
  }
  return null;
}

const PSQL = findPsql();

function psql(sqlOrFile, { database = PG.database, file = false, quiet = true } = {}) {
  if (!PSQL) die('psql not found. Install PostgreSQL 17 (see README) or use `make dev-docker`.');
  const flags = [
    '-h',
    PG.host,
    '-p',
    PG.port,
    '-U',
    PG.user,
    '-d',
    database,
    '-v',
    'ON_ERROR_STOP=1',
  ];
  if (quiet) flags.push('-q');
  flags.push(file ? '-f' : '-c', sqlOrFile);
  return spawnSync(PSQL, flags, {
    encoding: 'utf8',
    env: { ...process.env, PGPASSWORD: PG.password },
  });
}

function waitForPort(host, port, timeoutMs = 15000) {
  const deadline = Date.now() + timeoutMs;
  return new Promise((resolveWait) => {
    const attempt = () => {
      const socket = createConnection({ host, port: Number(port) });
      socket.once('connect', () => {
        socket.destroy();
        resolveWait(true);
      });
      socket.once('error', () => {
        socket.destroy();
        if (Date.now() > deadline) resolveWait(false);
        else setTimeout(attempt, 300);
      });
    };
    attempt();
  });
}

async function ensurePostgres() {
  const up = await waitForPort(PG.host, PG.port, 3000);
  if (!up) {
    die(
      `No PostgreSQL on ${PG.host}:${PG.port}.\n` +
        (IS_WINDOWS
          ? 'Start it with:  net start postgresql-x64-17\n'
          : 'Start your postgres service, or run `make dev-docker`.\n'),
    );
  }

  const exists = psql(`select 1 from pg_database where datname = '${PG.database}'`, {
    database: 'postgres',
  });
  if (!exists.stdout?.includes('1')) {
    say('postgres', `creating database ${PG.database}`);
    const created = psql(`create database ${PG.database}`, { database: 'postgres' });
    if (created.status !== 0) die(`could not create the database:\n${created.stderr}`);
  }

  const roles = psql(join(REPO, 'db', 'init', '00_roles.sql'), { file: true, quiet: false });
  if (roles.status !== 0) die(`db/init/00_roles.sql failed:\n${roles.stderr}`);
  say('postgres', `ready on ${PG.host}:${PG.port}/${PG.database}, six roles present`);
}

function resetDatabase() {
  say('postgres', `dropping ${PG.database}`);
  const dropped = psql(`drop database if exists ${PG.database} with (force)`, {
    database: 'postgres',
  });
  if (dropped.status !== 0) die(`could not drop the database:\n${dropped.stderr}`);
  say('postgres', 'dropped');
}

// ---------------------------------------------------------------------------
// Services
// ---------------------------------------------------------------------------

/** The Python services, in dependency order. */
function services() {
  const shared = {
    FORTITUDE_ENV: 'local',
    LOG_FORMAT: env.LOG_FORMAT ?? 'console',
    // Real prices need the production host (the testnet lists 17 perpetuals and
    // lacks oil and the equities). This reads that host for DATA and nothing
    // else: it cannot enable trading, which DELTA_ENV=live plus the two LIVE_*
    // flags do, and this script never sets any of those. Every service gets the
    // same value because the api's trading service filters instruments by it.
    MARKET_DATA_HOST: env.MARKET_DATA_HOST ?? 'production',
  };

  const list = [
    { name: 'api', command: 'uv', args: ['run', 'python', '-m', 'fortitude_api'] },
    { name: 'engine', command: 'uv', args: ['run', 'python', '-m', 'fortitude_engine'] },
    {
      name: 'worker',
      command: 'uv',
      args: ['run', 'python', '-m', 'fortitude_worker', '--queues', 'default,ingest,notify'],
    },
  ];

  if (WANT_WEB) {
    list.push({
      name: 'web',
      command: 'pnpm',
      args: ['--filter', '@fortitude/web', 'dev'],
    });
  }

  return list.map((service) => ({
    ...service,
    env: { ...env, ...shared, SERVICE_NAME: service.name === 'web' ? 'api' : service.name },
  }));
}

const children = [];
let shuttingDown = false;

function start({ name, command, args: commandArgs, env: childEnv }) {
  // pnpm and uv are .CMD shims on Windows; CreateProcess will not run those
  // without a shell. Passing one pre-joined string rather than `shell: true`
  // plus an args array avoids Node's DEP0190 warning; every argument here is a
  // literal from `services()`, so there is nothing to escape.
  const [file, spawnArgs, options] = IS_WINDOWS
    ? [[command, ...commandArgs].join(' '), undefined, { shell: true }]
    : [command, commandArgs, {}];

  const child = spawn(file, spawnArgs, {
    cwd: REPO,
    env: childEnv,
    stdio: ['ignore', 'pipe', 'pipe'],
    ...options,
  });

  child.stdout.on('data', (data) => say(name, data.toString()));
  child.stderr.on('data', (data) => say(name, data.toString()));
  child.on('exit', (code, signal) => {
    if (shuttingDown) return;
    say('dev', `${name} exited (${signal ?? code}). Stopping everything.`);
    shutdown(code ?? 1);
  });

  children.push({ name, child });
  return child;
}

function shutdown(code = 0) {
  if (shuttingDown) return;
  shuttingDown = true;
  say('dev', 'stopping');
  for (const { child } of children) {
    if (child.exitCode !== null) continue;
    if (IS_WINDOWS) spawnSync('taskkill', ['/pid', String(child.pid), '/t', '/f']);
    else child.kill('SIGTERM');
  }
  setTimeout(() => process.exit(code), 500);
}

function stopStragglers() {
  // Only the Fortitude processes: matching on the module name avoids killing
  // somebody's unrelated uvicorn.
  if (IS_WINDOWS) {
    spawnSync('powershell', [
      '-NoProfile',
      '-Command',
      "Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -match 'fortitude_(api|engine|worker|agent)' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }",
    ]);
  } else {
    spawnSync('pkill', ['-f', 'fortitude_(api|engine|worker|agent)']);
  }
  say('dev', 'stopped any running Fortitude services');
}

// ---------------------------------------------------------------------------

async function main() {
  if (args.has('--down')) {
    stopStragglers();
    return;
  }

  if (args.has('--db-reset')) {
    resetDatabase();
    // Recreate it here, not on the next `make dev`: `make db-reset` runs this
    // and then `make migrate`, and alembic needs a database to connect to.
    await ensurePostgres();
    return;
  }

  if (!existsSync(join(REPO, '.env'))) {
    say('dev', 'No .env found. Copy .env.example to .env; placeholders are fine for local work.');
  }

  await ensurePostgres();

  for (const service of services()) start(service);

  process.on('SIGINT', () => shutdown(0));
  process.on('SIGTERM', () => shutdown(0));

  const apiUp = await waitForPort('127.0.0.1', env.API_PORT ?? '8000', 30000);
  say(
    'dev',
    apiUp
      ? [
          'up:',
          '  api      http://localhost:8000/healthz',
          '  engine   http://localhost:9101/healthz',
          WANT_WEB ? '  web      http://localhost:3000' : null,
          '',
          'Ctrl-C to stop.',
        ]
          .filter(Boolean)
          .join('\n')
      : 'the api did not come up on :8000. Its output is above.',
  );
}

main().catch((error) => die(String(error?.stack ?? error)));
