'use client';

import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { useEffect, useMemo, useState, useSyncExternalStore, type ReactNode } from 'react';

import { MoneyText, Pill, cn } from '@fortitude/ui';

// Direct paths, not the kisa index: the index re-exports the chat, which reads the api.
import { KisaFace } from '../kisa/face';
import { type KisaTourStep } from '../kisa/kisa-provider';
import { ShowMeAround, useFirstVisitTour } from '../kisa/tour';
import { FeedbackForm } from '../feedback/feedback-form';
import { PaperReset } from './paper-reset';
import { QuietHoursControl } from './quiet-hours';
import { deviceLabel } from '../../lib/device';
import { istStamp } from '../../lib/news-view';
import { signOutHere } from '../../lib/api/sign-out';
import { clearHabitProfile, endSession, savePreferences } from '../../lib/api/actions';
import {
  DEFAULT_QUIET_HOURS,
  type AccessLogRow,
  type ExportResponse,
  type HabitProfile,
  type MeSettingsResponse,
  type PaperAccountResponse,
  type SessionRow,
} from '../../lib/wire/trust';

/**
 * S32, settings (Y3, Y4, C4, G5, G10, Z4), on the Kisa design
 * (`docs/design/kisa/settings.html`): one page with sections and a list that
 * follows the scroll, because on a phone a settings tree is worse than a long
 * page.
 *
 * **This screen is four calls, not one** (module-4.md section 10), plus the
 * limits read for the summary card. The props below are kept apart on purpose:
 * when `/v1/me/access-log` fails there is no reason to lose the account
 * section with it.
 *
 * What it writes, and only through the api: the reset (preview first, with the
 * server's figure), quiet hours (`PUT /v1/me/quiet-hours`), how he decides
 * (`PUT /v1/me/preferences`), signing a device out
 * (`DELETE /v1/me/sessions/{id}`) and clearing the habit profile.
 *
 * Three things here are wording, and the wording is the feature:
 *
 * - **The tax note is the api's sentence, verbatim** (`copy.EXPORT_TAX_NOTE`).
 * - **Clearing the habit profile stops the counting.** Nothing is erased, and
 *   this screen does not say it is.
 * - **A reset shows the rupee result before it runs**, from the server.
 *
 * Feedback is `FeedbackForm` (`POST /v1/feedback`), the same form as /feedback.
 *
 * Not drawn, for want of an endpoint: asking for a copy of the data or for it
 * to be removed (handled by hand), and
 * the push "Allow" button (the browser can grant permission, but nothing here
 * subscribes the device yet, so "Allowed" would be a promise nobody keeps).
 */

const LABEL = 'text-fg-3 text-xs font-semibold uppercase tracking-[0.08em]';
const CARD = 'rounded-card border-line-strong bg-raised shadow-card border p-5 scroll-mt-24';

const SECTIONS = [
  ['account', 'Paper account'],
  ['feedback', 'Send feedback'],
  ['limits', 'Limits and quiet hours'],
  ['decide', 'How you decide'],
  ['privacy', 'Your privacy'],
  ['log', 'Who saw your data'],
  ['sessions', 'Signed-in devices'],
  ['export', 'Export your trades'],
  ['phone', 'Phone and alerts'],
] as const;

/** G5's five answers, in the design's words. The api holds the codes. */
const DECIDE: readonly { code: string; title: string; line: string }[] = [
  { code: 'news', title: 'News', line: 'What is happening in the world.' },
  { code: 'research', title: 'Analyst research', line: 'Notes from people who study a market.' },
  { code: 'charts', title: 'Charts', line: 'Reading the price lines.' },
  { code: 'link', title: 'A link or screenshot', line: 'Something you saw elsewhere.' },
  { code: 'strategy', title: 'Let a strategy do it', line: 'A tested plan you watch.' },
];

/** The home routes `fortitude_api.routing` answers with, in plain words. */
const HOME_WORDS: Readonly<Record<string, string>> = {
  gold_chart: 'the gold chart',
  headlines: 'the headlines',
  research_view: 'research',
  chart_trading: 'chart trading',
  strategy_marketplace: 'the strategy marketplace',
};

function Section({
  id,
  title,
  aside,
  children,
}: {
  id: string;
  title: string;
  aside?: ReactNode;
  children: ReactNode;
}) {
  return (
    <section id={id} aria-label={title} className={CARD}>
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
        <h2 className="text-xl font-bold">{title}</h2>
        {aside}
      </div>
      {children}
    </section>
  );
}

const BTN_GHOST =
  'border-line-faint hover:bg-hover inline-flex min-h-11 items-center justify-center rounded-full border px-4 text-sm font-semibold disabled:opacity-60';

export interface LimitsSummary {
  perTradePaise?: string;
  dayPaise?: string;
  leverage?: string;
  open?: string;
  trades?: string;
}

export interface SettingsViewProps {
  me: MeSettingsResponse;
  accessLog: AccessLogRow[];
  paperAccount: PaperAccountResponse;
  exportInfo: ExportResponse;
  /**
   * The one block with no read endpoint behind it. Null on a real api: the
   * counts are not invented, only the clear button is offered. Present only
   * under `FORTITUDE_FIXTURES=1`, from `lib/fixtures/habit.ts`.
   */
  habitProfile: HabitProfile | null;
  /** Every column of the trades CSV, from `trades.TRADES_HEADER`. */
  exportColumns: readonly string[];
  exportMaxRows: number;
  /** His signed limits, for the summary card. Null when `/v1/limits` could not be read. */
  limits?: LimitsSummary | null;
  /** Equity now, from `/v1/account`. Null when it could not be read: the figure is left out. */
  nowPaise?: string | null;
}

export function SettingsView({
  me,
  accessLog,
  paperAccount,
  exportInfo,
  habitProfile,
  exportColumns,
  exportMaxRows,
  limits = null,
  nowPaise = null,
}: SettingsViewProps) {
  const account = me.paperAccount;
  const [active, setActive] = useState<string>('account');

  useEffect(() => {
    const els = SECTIONS.map(([id]) => document.getElementById(id)).filter(
      (el): el is HTMLElement => el !== null,
    );
    if (typeof IntersectionObserver === 'undefined' || els.length === 0) return;
    const io = new IntersectionObserver(
      (entries) => {
        for (const e of entries) if (e.isIntersecting) setActive(e.target.id);
      },
      { rootMargin: '-30% 0px -60% 0px' },
    );
    els.forEach((el) => io.observe(el));
    return () => io.disconnect();
  }, []);

  const tour = useMemo<KisaTourStep[]>(
    () => [
      {
        el: '#settings-side',
        text: 'Everything about your account lives here, one section at a time.',
      },
      {
        el: '#account',
        text: 'Start again with fresh practice money. It closes your open trades, so it shows you what that comes to before anything happens.',
      },
      {
        el: '#decide',
        text: 'How you like to decide. It only changes what Fortitude shows you first. Change it whenever you like.',
      },
      {
        el: '#log',
        text: 'Every time anything reads your data, me included, it shows here.',
      },
    ],
    [],
  );
  useFirstVisitTour('settings', tour);

  return (
    <>
      <div className="mt-2 flex flex-wrap items-end justify-between gap-3">
        <div>
          <p className={LABEL}>You</p>
          <h1 className="text-[28px] font-bold leading-[1.1] sm:text-[34px]">Settings</h1>
        </div>
        <ShowMeAround />
      </div>

      <div className="mt-5 grid items-start gap-6 lg:grid-cols-[220px_1fr]">
        <nav
          id="settings-side"
          aria-label="Settings sections"
          className="bg-raised rounded-card border-line-strong top-24 hidden flex-col gap-0.5 border p-2 lg:sticky lg:flex"
        >
          {SECTIONS.map(([id, label]) => (
            <a
              key={id}
              href={`#${id}`}
              aria-current={active === id ? 'location' : undefined}
              className={cn(
                'rounded-[12px] px-3 py-2 text-sm font-medium',
                active === id ? 'bg-fg text-white' : 'text-fg-2 hover:bg-hover',
              )}
            >
              {label}
            </a>
          ))}
        </nav>

        <div className="flex min-w-0 flex-col gap-5">
          {/* Y4: paper account */}
          <Section
            id="account"
            title="Paper account"
            aside={<Pill tone="neutral">Not real money</Pill>}
          >
            {account === null ? (
              <p className="text-fg-2 text-sm">
                You do not have a paper account yet. One is made when you finish signing up.
              </p>
            ) : (
              <>
                <div className="flex flex-wrap gap-7">
                  {nowPaise === null ? null : (
                    <div>
                      <div className={LABEL}>Now</div>
                      <MoneyText paise={nowPaise} size="lg" whole />
                    </div>
                  )}
                  <div>
                    <div className={LABEL}>You started with</div>
                    <MoneyText
                      paise={account.startingPaise}
                      size={nowPaise === null ? 'lg' : 'md'}
                      whole
                      className={nowPaise === null ? undefined : 'mt-1.5 block'}
                    />
                  </div>
                  <div>
                    <div className={LABEL}>Risk a trade, by default</div>
                    <MoneyText
                      paise={paperAccount.defaultRiskPaise}
                      size="md"
                      whole
                      className="mt-1.5 block"
                    />
                  </div>
                  <div>
                    <div className={LABEL}>Times you started again</div>
                    <div className="font-display mt-1.5 text-2xl font-bold">
                      {paperAccount.resetCount === 0
                        ? 'Not yet'
                        : paperAccount.resetCount === 1
                          ? 'Once'
                          : `${paperAccount.resetCount} times`}
                    </div>
                  </div>
                </div>
                <div className="border-line mt-5 border-t pt-4">
                  <h3 className="text-base font-bold">Start again</h3>
                  <p className="text-fg-2 mt-1 text-[13px]">
                    Pick how much practice money you want to start with.
                  </p>
                  <PaperReset startingPaise={account.startingPaise} allowed={account.allowed} />
                </div>
              </>
            )}
          </Section>

          {/* Z4: feedback, stored for the team (POST /v1/feedback) */}
          <Section
            id="feedback"
            title="Send feedback"
            aside={<span className="text-fg-3 text-[13px]">The team reads every note</span>}
          >
            <FeedbackForm screen="settings" />
          </Section>

          {/* limits and quiet hours */}
          <section
            id="limits"
            aria-label="Limits and quiet hours"
            className="grid scroll-mt-24 gap-4 md:grid-cols-2"
          >
            <Link href="/limits" className={cn(CARD, 'hover:border-fg-3 block')}>
              <div className={LABEL}>Your limits</div>
              <h3 className="mt-1.5 text-lg font-bold">
                {limits?.perTradePaise && limits.dayPaise ? (
                  <>
                    <MoneyText paise={limits.perTradePaise} whole /> a trade ·{' '}
                    <MoneyText paise={limits.dayPaise} whole /> a day
                  </>
                ) : (
                  'What you signed'
                )}
              </h3>
              {limits ? (
                <p className="text-fg-2 mt-1.5 text-[13px]">
                  {[
                    limits.leverage ? `${limits.leverage} leverage at most` : null,
                    limits.open ? `${limits.open} trades open` : null,
                    limits.trades ? `${limits.trades} a day` : null,
                  ]
                    .filter(Boolean)
                    .join(', ')}
                  .
                </p>
              ) : null}
              <div className="text-go mt-3 text-sm font-semibold">See today against them →</div>
              <p className="text-fg-3 mt-1 text-xs">
                Your limits and what runs on its own are on their own screen.
              </p>
            </Link>
            <QuietHoursControl initial={me.quietHours ?? DEFAULT_QUIET_HOURS} />
          </section>

          {/* G5: how you decide */}
          <DecideSection current={me.decide} />

          {/* privacy promise, and the habit profile */}
          <Section id="privacy" title="Your privacy">
            {[
              [
                'Your trades stay with us.',
                'No trading data goes to anyone else. We don’t sell it or share it.',
              ],
              [
                'Kisa sees only what a task needs.',
                'Explaining a trade, she reads that trade and its stop, and what she reads shows in the log below.',
              ],
              ['No training on your data.', 'Nothing you do here is used to train any AI.'],
            ].map(([head, line], i) => (
              <div
                key={head}
                className="border-line grid grid-cols-[30px_1fr] gap-3 border-b py-3 last:border-b-0"
              >
                <span className="bg-kisa-soft text-kisa-deep size-[30px] rounded-full text-center text-sm font-bold leading-[30px]">
                  {i + 1}
                </span>
                <div>
                  <b>{head}</b>
                  <div className="text-fg-2 text-[13px]">{line}</div>
                </div>
              </div>
            ))}
            <HabitBlock habitProfile={habitProfile} />
          </Section>

          {/* Y3: access log */}
          <Section
            id="log"
            title="Who saw your data"
            aside={<span className="text-fg-3 text-[13px]">Every read, kept for good</span>}
          >
            <p className="text-fg-2 mb-2 text-[13px]">
              Every read is logged, including ours, and you can see all of it.
            </p>
            {accessLog.length === 0 ? (
              <p className="text-fg-2 text-sm">Nobody but you has read your account.</p>
            ) : (
              <ul>
                {accessLog.map((row, i) => (
                  <li
                    key={`${row.at}-${row.what}-${i}`}
                    className="border-line flex flex-wrap justify-between gap-x-4 gap-y-0.5 border-b py-2.5 text-sm last:border-b-0"
                  >
                    <div>
                      <b>{row.who}</b>
                      {row.why ? `, ${row.why}` : ''}
                      <div className="text-fg-2 text-[13px]">{row.what}</div>
                    </div>
                    <span className="num text-fg-3 text-[13px]">{istStamp(row.at)}</span>
                  </li>
                ))}
              </ul>
            )}
          </Section>

          {/* sessions */}
          <SessionsSection sessions={me.sessions} devices={me.devices.length} />

          {/* C4: export */}
          <Section id="export" title="Export your trades">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div className="max-w-[520px]">
                <b>Your trades as a spreadsheet</b>
                <div className="text-fg-2 text-[13px]">
                  One row per closed trade, up to{' '}
                  <span className="num">{exportMaxRows.toLocaleString('en-IN')}</span> rows, with
                  its rupee result, fees and funding: {exportColumns.slice(0, 6).join(', ')} and{' '}
                  <span className="num">{exportColumns.length - 6}</span> more. Times in IST.
                </div>
                {exportInfo.openNote === undefined ? null : (
                  <div className="text-fg-3 mt-1 text-[13px]">
                    {exportInfo.openNote} They are not in the trades file.
                  </div>
                )}
              </div>
              <a
                href="/api/v1/export/trades.csv"
                className="bg-accent hover:bg-accent-deep inline-flex min-h-11 items-center rounded-full px-5 text-sm font-semibold text-white"
              >
                Download CSV
              </a>
            </div>
            <div className="border-nudge-line bg-kisa-soft/40 rounded-kisa mt-4 flex gap-3 border px-4 py-3">
              <KisaFace size={28} />
              <p className="text-sm">{exportInfo.taxNote}</p>
            </div>
          </Section>

          {/* G10: phone */}
          <PhoneSection />
        </div>
      </div>
    </>
  );
}

function DecideSection({ current }: { current: string | null }) {
  const [chosen, setChosen] = useState<string | null>(current);
  const [status, setStatus] = useState<
    | { state: 'idle' }
    | { state: 'saving'; code: string }
    | { state: 'saved'; home: string }
    | { state: 'failed'; message: string }
  >({ state: 'idle' });

  async function pick(code: string) {
    if (status.state === 'saving' || code === chosen) return;
    const before = chosen;
    setChosen(code);
    setStatus({ state: 'saving', code });
    const result = await savePreferences(code);
    if (result.ok) setStatus({ state: 'saved', home: result.value.home });
    else {
      setChosen(before);
      setStatus({ state: 'failed', message: result.message });
    }
  }

  return (
    <Section
      id="decide"
      title="How you decide"
      aside={<span className="text-fg-3 text-[13px]">You can change this any time</span>}
    >
      <p className="text-fg-2 mb-3.5 text-[13px]">
        {current === null
          ? 'You have not answered that yet, so Fortitude starts you on the chart.'
          : 'You told us this when you joined.'}{' '}
        It only changes what Fortitude shows you first. Every way to trade stays open to you.
      </p>
      <div
        role="radiogroup"
        aria-label="How you decide"
        className="grid gap-2.5 sm:grid-cols-2 lg:grid-cols-3"
      >
        {DECIDE.map((d) => {
          const on = chosen === d.code;
          return (
            <button
              key={d.code}
              type="button"
              role="radio"
              aria-checked={on}
              disabled={status.state === 'saving'}
              onClick={() => void pick(d.code)}
              className={cn(
                'rounded-kisa flex min-h-11 flex-col items-start gap-0.5 border px-4 py-3 text-left disabled:opacity-70',
                on ? 'border-fg bg-fg text-white' : 'border-line-faint bg-raised hover:bg-hover',
              )}
            >
              <b className="text-sm">{d.title}</b>
              <span className={cn('text-[13px]', on ? 'text-white/80' : 'text-fg-2')}>
                {d.line}
              </span>
            </button>
          );
        })}
      </div>
      <div className="mt-3 text-sm" aria-live="polite">
        {status.state === 'saving' ? <span className="text-fg-2">Saving…</span> : null}
        {status.state === 'saved' ? (
          <span>
            <b>Saved.</b> Fortitude will start you on{' '}
            {HOME_WORDS[status.home] ?? 'the screen that fits'}.
          </span>
        ) : null}
        {status.state === 'failed' ? (
          <span role="alert" className="text-down">
            Not changed. {status.message}
          </span>
        ) : null}
      </div>
    </Section>
  );
}

function HabitBlock({ habitProfile }: { habitProfile: HabitProfile | null }) {
  const [clearing, setClearing] = useState(false);
  const [cleared, setCleared] = useState<string | null>(null);
  const [clearError, setClearError] = useState<string | null>(null);

  async function clearHabits() {
    setClearing(true);
    setClearError(null);
    const result = await clearHabitProfile();
    setClearing(false);
    if (result.ok) setCleared(result.value.message);
    else setClearError(result.message);
  }

  return (
    <div className="border-line mt-2 border-t pt-4">
      <h3 className="text-base font-bold">Habits worth knowing about</h3>
      <p className="text-fg-2 mb-2 mt-1 text-[13px]">
        Counted from your own trades, and never pooled with anybody else&apos;s.
      </p>
      {cleared !== null ? (
        <p role="status" className="text-sm">
          {cleared}
        </p>
      ) : (
        <>
          {habitProfile === null ? (
            <p className="text-fg-3 text-[13px]">
              Clearing it stops the counting. Your trades stay as they are, and a note that explains
              a past nudge stays with that nudge.
            </p>
          ) : (
            <>
              <ul className="flex flex-col gap-2">
                {habitProfile.patterns.map((pattern) => (
                  <li
                    key={pattern.pattern}
                    className="flex flex-wrap items-baseline gap-x-3 text-sm"
                  >
                    <span>{pattern.label}</span>
                    <span className="num text-fg-2 ml-auto text-[13px]">
                      {pattern.count} trades
                    </span>
                  </li>
                ))}
              </ul>
              <p className="text-fg-3 mt-3 text-[13px]">{habitProfile.clearNote}</p>
            </>
          )}
          {clearError === null ? null : (
            <p role="alert" className="text-down mt-3 text-[13px]">
              Not cleared. {clearError}
            </p>
          )}
          <button
            type="button"
            disabled={clearing}
            onClick={() => void clearHabits()}
            className={cn(BTN_GHOST, 'mt-3')}
          >
            {clearing ? 'Clearing…' : 'Clear my habit profile'}
          </button>
        </>
      )}
    </div>
  );
}

function SessionsSection({ sessions, devices }: { sessions: SessionRow[]; devices: number }) {
  const router = useRouter();
  const [ended, setEnded] = useState<ReadonlySet<string>>(new Set());
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const others = sessions.filter((s) => !s.current && !ended.has(s.id));

  async function out(ids: readonly string[]) {
    setError(null);
    for (const sid of ids) {
      setBusy(sid);
      const result = await endSession(sid);
      if (!result.ok) {
        setError(result.message);
        break;
      }
      setEnded((prev) => new Set(prev).add(sid));
    }
    setBusy(null);
  }

  /** Ends the session this browser is using, then goes back to sign-in. */
  async function outHere() {
    setError(null);
    setBusy('here');
    const result = await signOutHere();
    if (!result.ok) {
      setError(result.message);
      setBusy(null);
      return;
    }
    router.push('/access');
  }

  return (
    <Section
      id="sessions"
      title="Signed-in devices"
      aside={
        others.length > 0 ? (
          <button
            type="button"
            disabled={busy !== null}
            onClick={() => void out(others.map((s) => s.id))}
            className={BTN_GHOST}
          >
            Sign out all others
          </button>
        ) : null
      }
    >
      <ul>
        {sessions.map((s) => (
          <li
            key={s.id}
            className="border-line flex flex-wrap items-center justify-between gap-3 border-b py-3 last:border-b-0"
          >
            <div>
              <b>{deviceLabel(s.device)}</b>{' '}
              {s.current ? <Pill tone="protected">This device</Pill> : null}
              <div className="text-fg-3 num text-xs">
                {ended.has(s.id)
                  ? 'Signed out just now'
                  : `Signed in ${istStamp(s.signedInAt)} India time`}
              </div>
            </div>
            {ended.has(s.id) ? (
              <span className="text-fg-3 text-[13px]">Signed out</span>
            ) : (
              <button
                type="button"
                disabled={busy !== null}
                onClick={() => void (s.current ? outHere() : out([s.id]))}
                className="bg-hover hover:bg-paper-2 inline-flex min-h-11 items-center rounded-full px-4 text-sm font-semibold disabled:opacity-60"
              >
                {busy === s.id || (s.current && busy === 'here') ? 'Signing out…' : 'Sign out'}
              </button>
            )}
          </li>
        ))}
      </ul>
      {error === null ? null : (
        <p role="alert" className="text-down mt-2 text-[13px]">
          {error}
        </p>
      )}
      {devices === 0 ? null : (
        <p className="text-fg-3 mt-3 text-[13px]">
          {devices} device{devices === 1 ? '' : 's'} can send you alerts.
        </p>
      )}
    </Section>
  );
}

const noSubscribe = () => () => undefined;

function PhoneSection() {
  // Read from this browser, never during the server render: null until hydrated.
  const installed = useSyncExternalStore(
    noSubscribe,
    () => window.matchMedia?.('(display-mode: standalone)').matches ?? false,
    () => null,
  );
  const push = useSyncExternalStore<'granted' | 'denied' | 'default' | 'none' | null>(
    noSubscribe,
    () => ('Notification' in window ? Notification.permission : 'none'),
    () => null,
  );

  const pushBadge =
    push === 'granted'
      ? { tone: 'protected' as const, text: 'Allowed in this browser' }
      : push === 'denied'
        ? { tone: 'warning' as const, text: 'Blocked' }
        : push === 'default'
          ? { tone: 'neutral' as const, text: 'Not asked yet' }
          : push === 'none'
            ? { tone: 'neutral' as const, text: 'Not on this browser' }
            : { tone: 'neutral' as const, text: 'Checking…' };

  return (
    <Section id="phone" title="Phone and alerts">
      <div className="border-line flex flex-wrap items-center justify-between gap-3 border-b py-3">
        <div>
          <b>Install the app</b>
          <div className="text-fg-3 text-xs">
            Android: Chrome menu, then Install app. iPhone (iOS 16.4 or later): Share, then Add to
            Home Screen.
          </div>
        </div>
        <Pill tone={installed ? 'protected' : 'neutral'}>
          {installed === null ? 'Checking…' : installed ? 'Installed' : 'Not installed here'}
        </Pill>
      </div>
      <div className="border-line flex flex-wrap items-center justify-between gap-3 border-b py-3">
        <div>
          <b>Push alerts</b>
          <div className="text-fg-3 text-xs">
            {push === 'denied'
              ? 'Turned off in your browser settings. Turn it on there.'
              : 'Stops hit, fills, and your daily summary. Turning them on from this screen is coming soon.'}
          </div>
        </div>
        <Pill tone={pushBadge.tone}>{pushBadge.text}</Pill>
      </div>
      <div className="flex flex-wrap items-center justify-between gap-3 py-3 opacity-70">
        <div>
          <b>WhatsApp alerts</b> <Pill tone="neutral">Coming later</Pill>
          <div className="text-fg-3 text-xs">Not ready yet. We&rsquo;ll tell you when it is.</div>
        </div>
      </div>
    </Section>
  );
}
