import { execFileSync } from 'node:child_process';
import { appendFileSync, existsSync, mkdirSync, readFileSync } from 'node:fs';
import { dirname } from 'node:path';
import { createServer, type Server } from 'node:net';

import { API_ORIGIN, MAIL_FILE, MAIL_PORT, REPO } from './env';

/**
 * Signing in for the browser tests, the way a trader does: an emailed one-time
 * code, then the terms, then the first question.
 *
 * Nothing here reaches around the api. The trader is created by the api's own
 * `create-admin` command (the documented way to make the first user), the code
 * arrives by SMTP at a sink this file runs, and the session is the cookie the
 * api itself sets. The one thing a test cannot do is read a code out of a real
 * inbox, which is what the sink stands in for.
 */

const SESSION_COOKIE = 'ftd_session';

export interface Session {
  cookie: string;
  csrf: string;
}

// ---------------------------------------------------------------------------
// A mail sink
// ---------------------------------------------------------------------------

export interface MailSink {
  server: Server;
  /** The newest six-digit code sent to `email`, waiting for it if need be. */
  codeFor(email: string, afterCount: number): Promise<string>;
  count(email: string): number;
  close(): Promise<void>;
}

export function startMailSink(): Promise<MailSink> {
  mkdirSync(dirname(MAIL_FILE), { recursive: true });
  const inbox = new Map<string, string[]>();
  const server = createServer((socket) => {
    socket.setEncoding('utf8');
    let buffer = '';
    let recipient = '';
    let inData = false;
    let body = '';
    const say = (line: string) => socket.write(`${line}\r\n`);
    say('220 e2e-mail ready');
    socket.on('data', (chunk: string) => {
      buffer += chunk;
      let newline: number;
      while ((newline = buffer.indexOf('\r\n')) !== -1) {
        const line = buffer.slice(0, newline);
        buffer = buffer.slice(newline + 2);
        if (inData) {
          if (line === '.') {
            inData = false;
            const code = /\b(\d{6})\b/.exec(body)?.[1];
            if (code !== undefined && recipient !== '') {
              inbox.set(recipient, [...(inbox.get(recipient) ?? []), code]);
              appendFileSync(MAIL_FILE, `${JSON.stringify({ to: recipient, code })}\n`);
            }
            body = '';
            say('250 Queued');
          } else {
            body += `${line}\n`;
          }
          continue;
        }
        const verb = line.split(' ', 1)[0].toUpperCase();
        if (verb === 'RCPT') {
          recipient = (/<([^>]+)>/.exec(line)?.[1] ?? '').toLowerCase();
          say('250 OK');
        } else if (verb === 'DATA') {
          inData = true;
          say('354 End with a single dot');
        } else if (verb === 'QUIT') {
          say('221 Bye');
          socket.end();
        } else if (verb === 'EHLO' || verb === 'HELO') {
          say('250 e2e-mail');
        } else {
          say('250 OK');
        }
      }
    });
    socket.on('error', () => undefined);
  });
  return new Promise((resolve, reject) => {
    server.once('error', reject);
    server.listen(MAIL_PORT, '127.0.0.1', () => {
      resolve({
        server,
        count: (email) => (inbox.get(email.toLowerCase()) ?? []).length,
        async codeFor(email, afterCount) {
          const deadline = Date.now() + 20_000;
          while (Date.now() < deadline) {
            const codes = inbox.get(email.toLowerCase()) ?? [];
            if (codes.length > afterCount) return codes[codes.length - 1];
            await new Promise((r) => setTimeout(r, 200));
          }
          throw new Error(`no sign-in code arrived for ${email}`);
        },
        close: () => new Promise((r) => server.close(() => r())),
      });
    });
  });
}

// ---------------------------------------------------------------------------
// The api
// ---------------------------------------------------------------------------

async function call(
  method: 'GET' | 'POST' | 'PUT',
  path: string,
  options: { body?: unknown; session?: Session } = {},
): Promise<{ status: number; body: unknown; setCookie: string[] }> {
  const headers: Record<string, string> = { accept: 'application/json' };
  if (options.body !== undefined) headers['content-type'] = 'application/json';
  if (options.session) {
    headers.cookie = `${SESSION_COOKIE}=${options.session.cookie}`;
    if (method !== 'GET') headers['x-fortitude-csrf'] = options.session.csrf;
  }
  const response = await fetch(`${API_ORIGIN}${path}`, {
    method,
    headers,
    body: options.body === undefined ? undefined : JSON.stringify(options.body),
  });
  const text = await response.text();
  let body: unknown = null;
  try {
    body = text === '' ? null : JSON.parse(text);
  } catch {
    body = text;
  }
  return { status: response.status, body, setCookie: response.headers.getSetCookie() };
}

/** Make (or re-activate) a user the way the api's own command does. */
export function createUser(email: string, name: string): void {
  execFileSync(
    'uv',
    ['run', 'python', '-m', 'fortitude_api.cli', 'create-admin', '--email', email, '--name', name],
    { cwd: REPO, stdio: 'pipe' },
  );
}

function expectOk(label: string, result: { status: number; body: unknown }): void {
  if (result.status >= 400) {
    throw new Error(`${label} answered ${result.status}: ${JSON.stringify(result.body)}`);
  }
}

export async function signIn(sink: MailSink, email: string): Promise<Session> {
  const before = sink.count(email);
  expectOk(
    'send code',
    await call('POST', '/v1/auth/otp/send', { body: { identifier: email, channel: 'email' } }),
  );
  const code = await sink.codeFor(email, before);
  const verified = await call('POST', '/v1/auth/otp/verify', {
    body: { identifier: email, code },
  });
  expectOk('verify code', verified);
  const cookieLine = verified.setCookie.find((c) => c.startsWith(`${SESSION_COOKIE}=`));
  const cookie = cookieLine?.split(';', 1)[0].slice(SESSION_COOKIE.length + 1);
  const csrf = (verified.body as { csrf?: unknown }).csrf;
  if (cookie === undefined || typeof csrf !== 'string') {
    throw new Error('the api did not set a session');
  }
  return { cookie, csrf };
}

/** The notice, the terms, and the first question: what a new trader walks through. */
export async function finishOnboarding(session: Session): Promise<void> {
  const me = (await call('GET', '/v1/me', { session })).body as { next_step?: string };
  if (me.next_step === 'notice') {
    expectOk('notice', await call('POST', '/v1/me/notice-viewed', { session }));
  }
  if (me.next_step === 'notice' || me.next_step === 'terms') {
    const terms = (await call('GET', '/v1/terms')).body as { version: string };
    expectOk(
      'terms',
      await call('POST', '/v1/consents', {
        session,
        body: { kind: 'terms', version: terms.version, accepted: true },
      }),
    );
  }
  if (me.next_step !== 'done') {
    expectOk(
      'first question',
      await call('PUT', '/v1/me/preferences', { session, body: { decide: 'charts' } }),
    );
  }
}

/**
 * A pending access request, for the admin to approve or decline. Returns false
 * when the api's per-address limit says no (three an hour), which is a fact
 * about the machine and not a failure of the app.
 */
export async function requestAccess(email: string, name: string): Promise<boolean> {
  const result = await call('POST', '/v1/access-requests', {
    body: { email, mobile: uniqueMobile(), name, note: 'End-to-end test request.' },
  });
  if (result.status === 429) return false;
  expectOk('access request', result);
  return true;
}

/** Emails of the requests still waiting, as the admin sees them. */
export async function pendingRequests(session: Session): Promise<string[]> {
  const result = await call('GET', '/v1/admin/access-requests?status=pending', { session });
  expectOk('list requests', result);
  const rows = (result.body as { requests?: { email: string; status: string }[] }).requests ?? [];
  return rows.filter((r) => r.status === 'pending').map((r) => r.email);
}

export { SESSION_COOKIE };

/** A mobile number no earlier request used: the api treats a repeat as the same person. */
function uniqueMobile(): string {
  return `+9198${String(Math.floor(Math.random() * 1e8)).padStart(8, '0')}`;
}

/** The codes sent to `email` so far, read from the sink's file (any process). */
export function codesFromFile(email: string): string[] {
  if (!existsSync(MAIL_FILE)) return [];
  return readFileSync(MAIL_FILE, 'utf8')
    .split('\n')
    .filter((line) => line !== '')
    .map((line) => JSON.parse(line) as { to: string; code: string })
    .filter((m) => m.to === email.toLowerCase())
    .map((m) => m.code);
}
