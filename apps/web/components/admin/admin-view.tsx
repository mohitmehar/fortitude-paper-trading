'use client';

import Link from 'next/link';
import { useState } from 'react';

import { Callout, MoneyText, Pill } from '@fortitude/ui';

import { KillSwitchPanel } from './kill-switch';
import { KisaFace } from '../kisa/face';
import { approveRequest, declineRequest, revokeUser, type Outcome } from '../../lib/api/actions';
import { istStamp } from '../../lib/news-view';
import type { AccessApproval, ApprovalDelivery } from '../../lib/api/decode/actions';
import { barFor } from '../../lib/health-bars';
import type {
  AccessRequestsResponse,
  AdminHealthResponse,
  AdminUser,
  AiCostResponse,
  KillSwitch,
} from '../../lib/wire/admin';

/**
 * S33, the admin panel (Z1).
 *
 * The kill switch is first, because it is the thing someone opening this screen
 * in a hurry is reaching for. Then health, with unprotected positions at the
 * top of the signals, because that figure must be zero. Then the paper-fidelity
 * alerts, the traders, approvals, and the AI cost.
 *
 * Two things the AI-cost tab does not do: read a stored model output — there is
 * no field for one in `lib/wire/admin.ts` — and work out its own amber and red.
 * The server says which a row is.
 *
 * **Five calls, not one.** Module 4 drew the pending requests and the approved
 * traders from one response; `docs/schema-requests/module-4.md` section 10
 * found they are two routes, and the kill switch and the AI cost are two more.
 * Each arrives as its own prop, so a failed AI-cost read leaves the kill switch
 * and the health panel on screen — which on this screen of all screens is the
 * difference between a useful page and a blank one.
 */

export type AdminTab = 'health' | 'approvals' | 'cost';

/** What an approval did, in the server's terms (`delivery` on the answer). */
const APPROVED_TEXT: Record<ApprovalDelivery, string> = {
  email: 'Approved. The invite has been emailed.',
  'passcode-ready':
    'Approved. Nothing was emailed: they can sign in now with their email and the activation code. Send it to them yourself.',
  'passcode-blocked':
    'Approved, but an earlier account with this email was revoked, so they cannot sign in.',
};

/** With a code of his own, the sentence carries it: sending it is the admin's next step. */
function approvedText({ delivery, code }: AccessApproval): string {
  return delivery === 'passcode-ready' && code !== null
    ? `They’re in. Their activation code is ${code}. Email it to them: it works only with their email.`
    : APPROVED_TEXT[delivery];
}

type Step =
  | { state: 'idle' }
  | { state: 'confirming' }
  | { state: 'working' }
  | { state: 'done'; text: string }
  | { state: 'failed'; message: string };

export interface AdminViewProps {
  health: AdminHealthResponse;
  /** `GET /v1/admin/access-requests`: who is waiting, and the count against 10. */
  access: AccessRequestsResponse;
  /** `GET /v1/admin/users`: the traders, which is a different question. */
  users: AdminUser[];
  /** `GET /v1/admin/kill`. */
  kill: KillSwitch;
  cost: AiCostResponse;
  /** Kept for old callers: every section is on the page, so nothing is chosen first. */
  initialTab?: AdminTab;
}

export function AdminView({
  health,
  access,
  users,
  kill,
  cost,
  initialTab = 'health',
}: AdminViewProps) {
  // Every section is on the page now, as in the design; the prop is kept for old callers.
  void initialTab;
  // One entry per request or trader that has been acted on. Only a server
  // confirmation ever becomes "done"; a refusal stays on screen as its sentence.
  const [steps, setSteps] = useState<ReadonlyMap<string, Step>>(new Map());
  const [revoked, setRevoked] = useState<ReadonlySet<string>>(new Set());

  function mark(key: string, step: Step) {
    setSteps((previous) => new Map(previous).set(key, step));
  }

  async function act<T>(
    key: string,
    call: () => Promise<Outcome<T>>,
    doneText: string | ((value: T) => string),
  ) {
    mark(key, { state: 'working' });
    const result = await call();
    mark(
      key,
      result.ok
        ? {
            state: 'done',
            text: typeof doneText === 'string' ? doneText : doneText(result.value),
          }
        : { state: 'failed', message: result.message },
    );
    return result.ok;
  }

  // Someone let in or declined a moment ago stays on screen with the answer, but is no longer waiting.
  const waiting = access.requests.filter(
    (request) => steps.get(`request:${request.id}`)?.state !== 'done',
  ).length;

  return (
    <div className="flex flex-col gap-5">
      <div className="mt-2">
        <div className="flex flex-wrap items-center gap-2">
          <span className="bg-fg rounded-full px-2.5 py-0.5 text-xs font-bold text-white">
            Staff
          </span>
          <span className="text-fg-2 text-[13px]">
            Admin console · <span className="num">{access.activeTraders}</span> of{' '}
            <span className="num">{access.betaCap}</span> traders in the beta · all paper
          </span>
        </div>
        <h1 className="mt-2.5 text-[28px] font-bold leading-[1.1] sm:text-[34px]">Admin</h1>
        <div className="border-nudge-line bg-kisa-soft/40 rounded-kisa mt-4 flex max-w-[640px] gap-3 border px-4 py-3 text-sm">
          <KisaFace size={28} />
          <p>
            Counts only on this page. Every view here writes a line in each trader&rsquo;s access
            log, with your name and the reason.
          </p>
        </div>
      </div>

      <KillSwitchPanel initial={kill} />

      {/* Z5: health */}
      {
        <div className="flex flex-col gap-5">
          <section className="rounded-card border-line-strong bg-raised border p-4">
            <h2 className="text-base font-semibold">Now</h2>
            <p className="text-fg-3 mb-3 mt-1 text-[13px]">
              Refreshes every <span className="num">{health.refreshSeconds}</span> seconds.
            </p>
            <ul className="grid gap-2 sm:grid-cols-2">
              {health.signals.map((signal) => (
                <li
                  key={signal.key}
                  className={`rounded-section border px-3.5 py-3 ${
                    signal.status === 'red'
                      ? 'border-down/45 bg-risk-band'
                      : signal.status === 'amber'
                        ? 'border-warn-line bg-warn-bg'
                        : 'border-line bg-high'
                  }`}
                >
                  <p className="text-fg-2 text-[13px]">{signal.label}</p>
                  <p className="num mt-0.5 text-lg font-medium">{signal.value}</p>
                  <p className="text-fg-3 text-xs">
                    {barFor(signal.key) ?? 'no bar'}
                    {signal.status === 'red' ? ' · outside its bar' : ''}
                    {signal.status === 'unknown' ? ' · no data for this yet' : ''}
                    {signal.paused === true ? ' · new entries refused' : ''}
                  </p>
                </li>
              ))}
            </ul>
          </section>

          <section className="rounded-card border-line-strong bg-raised border p-4">
            <h2 className="text-base font-semibold">Paper fidelity</h2>
            <p className="text-fg-2 mb-3 mt-1 text-[13px]">
              Raised by the replay job when a fill, a fee or funding differed from the recorded book
              by more than the tolerance.
            </p>
            {health.fidelityAlerts === null ? (
              <p className="text-fg-2 text-[13px]">
                The replay job has not run yet, so there is nothing to compare against. That is not
                the same as finding no differences.
              </p>
            ) : health.fidelityAlerts.length === 0 ? (
              <p className="text-fg-2 text-[13px]">No differences over the tolerance.</p>
            ) : (
              <ul className="divide-line divide-y">
                {health.fidelityAlerts.map((alert) => (
                  <li key={`${alert.at}-${alert.kind}`} className="flex flex-col gap-0.5 py-2.5">
                    <span className="flex flex-wrap items-center gap-2 text-sm">
                      {alert.instrument}, {alert.kind}
                      {alert.resolved ? (
                        <Pill tone="protected">Looked at</Pill>
                      ) : (
                        <Pill tone="warning">Open</Pill>
                      )}
                      <span className="num text-fg-3 ml-auto text-xs">{alert.at}</span>
                    </span>
                    <span className="text-fg-2 text-[13px]">{alert.difference}</span>
                  </li>
                ))}
              </ul>
            )}
          </section>

          <section className="rounded-card border-line-strong bg-raised border p-4">
            <h2 className="text-base font-semibold">Traders</h2>
            <p className="text-fg-2 mb-3 mt-1 text-[13px]">
              Instrument, size and whether every position has a stop. Nothing they typed.
            </p>
            {health.tradersNote === undefined ? null : (
              <p className="text-fg-2 text-[13px]">{health.tradersNote}</p>
            )}
            <ul className="divide-line divide-y">
              {health.traders.map((trader) => (
                <li
                  key={trader.id}
                  className="flex flex-wrap items-center gap-x-4 gap-y-1 py-2.5 text-sm"
                >
                  <span className="font-medium">{trader.name}</span>
                  <span className="text-fg-2 text-[13px]">
                    <span className="num">{trader.openPositions}</span> open
                  </span>
                  {trader.allProtected ? (
                    <Pill tone="protected">All protected</Pill>
                  ) : (
                    <Pill tone="danger">A position has no stop</Pill>
                  )}
                  <span className="text-fg-2 text-[13px]">
                    <span className="num">{trader.missedCards}</span> missed cards
                  </span>
                  <span className="text-fg-3 ml-auto text-[13px]">
                    {trader.lastActive ?? 'never active'}
                  </span>
                </li>
              ))}
            </ul>
          </section>
        </div>
      }

      <div className="grid items-start gap-5 lg:grid-cols-2">
        {/* Z1: access */}
        {
          <div id="access" className="flex flex-col gap-5">
            <section className="rounded-card border-line-strong bg-raised border p-4">
              <div className="flex flex-wrap items-center gap-2">
                <h2 className="text-base font-semibold">Who is in</h2>
                <Pill tone="neutral">
                  <span className="num">{access.activeTraders}</span> of{' '}
                  <span className="num">{access.betaCap}</span>
                </Pill>
              </div>
              <p className="text-fg-2 mt-1 text-[13px]">
                A counter, not a limit: nothing in the code stops you going past it.
              </p>
            </section>

            <section className="rounded-card border-line-strong bg-raised border p-4">
              <h2 className="text-base font-semibold">
                Waitlist <span className="num text-fg-2 font-normal">({waiting})</span>
              </h2>
              <p className="text-fg-2 mt-1 text-[13px]">
                Everyone who asked to join and has not been answered yet, newest first.
              </p>
              <ul className="divide-line mt-2 divide-y">
                {access.requests.length === 0 ? (
                  <li className="text-fg-2 py-3 text-sm">Nobody is on the waitlist.</li>
                ) : null}
                {access.requests.map((request) => {
                  const step = steps.get(`request:${request.id}`) ?? { state: 'idle' as const };
                  const working = step.state === 'working';
                  return (
                    <li key={request.id} className="flex flex-col gap-1.5 py-3">
                      <span className="text-sm font-medium">{request.name}</span>
                      <span className="num text-fg-2 text-[13px]">{request.email}</span>
                      <span className="num text-fg-2 text-[13px]">{request.mobile}</span>
                      {request.note === '' ? null : (
                        <span className="text-fg-2 text-[13px]">{request.note}</span>
                      )}
                      <span className="num text-fg-3 text-xs">{istStamp(request.requestedAt)}</span>
                      {step.state === 'done' ? (
                        <span role="status" className="text-fg-2 mt-1 text-[13px]">
                          {step.text}
                        </span>
                      ) : (
                        <>
                          <span className="mt-1 flex flex-wrap gap-2">
                            <button
                              type="button"
                              disabled={working}
                              onClick={() =>
                                void act(
                                  `request:${request.id}`,
                                  () => approveRequest(request.id),
                                  approvedText,
                                )
                              }
                              className="rounded-control bg-accent min-h-11 px-4 text-sm font-medium text-white disabled:opacity-60"
                            >
                              {working ? 'Working…' : 'Let them in'}
                            </button>
                            <button
                              type="button"
                              disabled={working}
                              onClick={() =>
                                void act(
                                  `request:${request.id}`,
                                  () => declineRequest(request.id),
                                  'Declined. No email is sent on a decline.',
                                )
                              }
                              className="rounded-control border-line-faint text-fg-2 hover:text-fg min-h-11 border px-4 text-sm disabled:opacity-60"
                            >
                              Decline
                            </button>
                          </span>
                          {step.state === 'failed' ? (
                            <span role="alert" className="text-down mt-1 text-[13px]">
                              {step.message}
                            </span>
                          ) : null}
                        </>
                      )}
                    </li>
                  );
                })}
              </ul>
            </section>

            <section className="rounded-card border-line-strong bg-raised border p-4">
              <h2 className="text-base font-semibold">Codes, and taking someone out</h2>
              <p className="text-fg-2 mt-1 text-[13px]">
                Revoking ends every session that trader has at once and blocks the next sign-in.
                Their positions keep their stops, and their history stays for the readout.
              </p>
              <ul className="mt-3 flex flex-col gap-2">
                {users.map((trader) => {
                  const key = `user:${trader.id}`;
                  const step = steps.get(key) ?? { state: 'idle' as const };
                  const status = revoked.has(trader.id) ? 'revoked' : trader.status;
                  return (
                    <li key={trader.id} className="flex flex-wrap items-center gap-3 text-sm">
                      <span>{trader.name}</span>
                      <span className="num text-fg-2 text-[13px]">{trader.email}</span>
                      {status === 'active' ? null : <Pill tone="neutral">{status}</Pill>}
                      {status === 'active' && trader.activationCode !== null ? (
                        <span className="text-fg-2 text-[13px]">
                          Code{' '}
                          <span className="num text-fg font-medium">{trader.activationCode}</span>
                        </span>
                      ) : null}
                      {status === 'revoked' ? (
                        step.state === 'done' ? (
                          <span role="status" className="text-fg-2 ml-auto text-[13px]">
                            {step.text}
                          </span>
                        ) : null
                      ) : step.state === 'confirming' ? (
                        <span className="ml-auto flex flex-wrap gap-2">
                          <button
                            type="button"
                            onClick={async () => {
                              mark(key, { state: 'working' });
                              const result = await revokeUser(trader.id);
                              if (!result.ok) {
                                mark(key, { state: 'failed', message: result.message });
                                return;
                              }
                              setRevoked((previous) => new Set(previous).add(trader.id));
                              const n = result.value.sessionsEnded;
                              mark(key, {
                                state: 'done',
                                text: `Revoked. ${n} sign-in${n === 1 ? '' : 's'} ended.`,
                              });
                            }}
                            className="rounded-control border-down text-down min-h-11 border px-4 text-sm font-medium"
                          >
                            Confirm: revoke {trader.name}
                          </button>
                          <button
                            type="button"
                            onClick={() => mark(key, { state: 'idle' })}
                            className="rounded-control border-line-strong text-fg-2 min-h-11 border px-4 text-sm"
                          >
                            Keep access
                          </button>
                        </span>
                      ) : (
                        <span className="ml-auto flex flex-wrap items-center gap-3">
                          {step.state === 'failed' ? (
                            <span role="alert" className="text-down text-[13px]">
                              {step.message}
                            </span>
                          ) : null}
                          <button
                            type="button"
                            disabled={step.state === 'working'}
                            onClick={() => mark(key, { state: 'confirming' })}
                            className="rounded-control border-line-strong text-fg-2 hover:text-fg min-h-11 border px-4 text-sm disabled:opacity-60"
                          >
                            {step.state === 'working' ? 'Working…' : 'Revoke'}
                          </button>
                        </span>
                      )}
                    </li>
                  );
                })}
              </ul>
            </section>
          </div>
        }

        {/* AI cost */}
        {
          <div id="cost" className="flex flex-col gap-5">
            <section className="rounded-card border-line-strong bg-raised border p-4">
              <h2 className="text-base font-semibold">This week</h2>
              <p className="mt-1 text-lg font-medium">
                {cost.perActiveTraderWeekPaise === null ? (
                  'No active traders this week'
                ) : (
                  <>
                    <MoneyText paise={cost.perActiveTraderWeekPaise} whole /> per active trader
                  </>
                )}
              </p>
              <p className="text-fg-2 mt-0.5 text-[13px]">
                Against a bar of <MoneyText paise={cost.barPaise} whole />, over{' '}
                <span className="num">{cost.activeTraders}</span> active traders. The safety cap is{' '}
                <MoneyText paise={cost.dailyCapPaise} whole /> a trader a day.
              </p>
              {cost.withinBar === false ? (
                <Callout tone="warning" className="mt-3">
                  That is over the bake-off bar for this week.
                </Callout>
              ) : null}
            </section>

            <section className="rounded-card border-line-strong bg-raised border p-4">
              <h2 className="mb-3 text-base font-semibold">By trader</h2>
              <ul className="flex flex-col gap-3">
                {cost.rows.map((row) => (
                  <li
                    key={row.userId}
                    className={`rounded-section border px-3.5 py-3 ${
                      row.status === 'red'
                        ? 'border-down/45 bg-risk-band'
                        : row.status === 'amber'
                          ? 'border-warn-line bg-warn-bg'
                          : 'border-line bg-high'
                    }`}
                  >
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="text-sm font-medium">{row.name}</span>
                      {row.status === 'red' ? (
                        <Pill tone="danger">
                          At the cap: <MoneyText paise={row.todayPaise} whole /> of{' '}
                          <MoneyText paise={cost.dailyCapPaise} whole />
                        </Pill>
                      ) : row.status === 'amber' ? (
                        <Pill tone="warning">Near the cap today</Pill>
                      ) : null}
                      <span className="num ml-auto text-[13px]">
                        today <MoneyText paise={row.todayPaise} whole /> · week{' '}
                        <MoneyText paise={row.weekPaise} whole /> · all{' '}
                        <MoneyText paise={row.totalPaise} whole />
                      </span>
                    </div>
                    <ul className="text-fg-2 mt-2 flex flex-wrap gap-x-4 gap-y-1 text-[13px]">
                      {row.tasks.map((task) => (
                        <li key={task.task}>
                          {task.task} <MoneyText paise={task.todayPaise} whole /> ·{' '}
                          <span className="num">{task.calls}</span> calls
                        </li>
                      ))}
                    </ul>
                  </li>
                ))}
              </ul>
              <p className="text-fg-3 mt-3 text-[13px]">
                Cost and task only. This view never loads what a model wrote.
              </p>
            </section>
          </div>
        }
      </div>

      <p className="text-fg-3 text-[13px]">
        The bake-off readout is on{' '}
        <Link href="/admin/bakeoff" className="text-link hover:text-link-hover">
          its own screen
        </Link>
        . Traders&rsquo; notes are on{' '}
        <Link href="/admin/feedback" className="text-link hover:text-link-hover">
          the feedback screen
        </Link>
        .
      </p>
    </div>
  );
}
