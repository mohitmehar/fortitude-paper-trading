import Link from 'next/link';
import type { ReactNode } from 'react';

import { KisaFace, MoneyText, Pill } from '@fortitude/ui';

import { apiStateMessage } from '@/components/api-state';
import { AssetBadge } from '@/components/automate/asset-badge';
import { istDay } from '@/components/automate/dates';
import { marketOwners, ownerLabel } from '@/components/automate/owners';
import { PageHead } from '@/components/automate/page-head';
import { RunningRow } from '@/components/automate/running-row';
import { ScreenTour } from '@/components/automate/screen-tour';
import { AGENT_OPEN } from '@/lib/agent-open';
import { getAutomateHub, type Read } from '@/lib/api/automate';
import type { MyRule } from '@/lib/wire/rules';
import type { LimitsResponse, RunAutonomy } from '@/lib/wire/trust';

export const metadata = { title: 'Automate · Fortitude' };

export const instant = false;

/**
 * Automate: what runs for the trader, sorted by who made it.
 *
 * "Running now" comes first, one row per run that is on (a rule of his, a
 * strategy of ours, or the event agent) with who made it, its market and
 * whether it is running or paused. Then three groups, each saying who made it,
 * what it may do, its limits and whether it runs.
 *
 * Every line is a server answer: his rules and their gates (`GET /v1/rules`),
 * the runs that are on (`GET /v1/limits`, which also carries his limits), the
 * tested strategies (`GET /v1/strategies`), the event agent's mandate
 * (`GET /v1/agent/mandate`) and his open trades (`GET /v1/positions`). A
 * source that cannot be read says so in its own card; nothing is filled in.
 *
 * Left out, for want of a source: **today's result per run in rupees**. No
 * endpoint attributes a day's profit or loss to a rule, strategy or agent
 * (`/v1/limits` counts losses for the whole account only), so a figure here
 * would be one this page worked out. It goes in when the api sends it. Also
 * left out: a strategy run's budget, and "New York opens 8:00 pm".
 */

const TOUR = [
  {
    el: '#running',
    text: 'Everything that is running for you right now: when it last looked, what it decided, and a trade that is waiting for you. Pause or switch one off here.',
  },
  {
    el: '#groups',
    text: AGENT_OPEN
      ? 'Three kinds: rules you wrote, strategies we tested, and the event agent. A rule or strategy asks you each time or places trades for you: you choose when you switch it on. The agent always asks.'
      : 'Rules you wrote and strategies we tested. Each asks you every time or places trades for you: you choose when you switch it on. The event agent is coming soon.',
  },
  {
    el: '#owners',
    text: 'Only one thing may trade each market at a time, so two of them never pile into the same position.',
  },
];

const WAYS_IN = AGENT_OPEN ? 'Three ways in, one way out' : 'Two ways in, one way out';

const FLOW: { title: string; body: string; tone?: 'src' | 'you' }[] = [
  {
    title: AGENT_OPEN ? 'A rule, a strategy or the agent' : 'A rule or a strategy',
    body: 'spots a moment',
    tone: 'src',
  },
  { title: 'One trade card', body: "sized from the rupees you'll lose, always with a stop" },
  { title: 'The same checks', body: 'your limits, the stop, 5x at most' },
  {
    title: 'Your say',
    body: 'your slide, or the permission you signed at switch-on',
    tone: 'you',
  },
  { title: 'Checked again, then paper', body: 'filled on live prices, real fees' },
];

function Unreadable({ error }: { error: unknown }) {
  const { title, detail } = apiStateMessage(error);
  return (
    <p className="text-amber text-[13px]">
      <span className="font-semibold">{title}.</span> {detail}
    </p>
  );
}

function RunPill({ run }: { run: RunAutonomy | undefined }) {
  if (run === undefined) return null;
  if (run.ended === true) return <Pill tone="neutral">Ended</Pill>;
  return run.paused ? <Pill tone="warning">Paused</Pill> : <Pill tone="protected">Running</Pill>;
}

function runsOf(limits: Read<LimitsResponse>, kind: RunAutonomy['kind']): RunAutonomy[] {
  return limits.ok ? limits.value.runs.filter((r) => r.kind === kind) : [];
}

/** His own limits, as the api sends them: what any of these may use. */
function LimitsLine({ limits }: { limits: Read<LimitsResponse> }) {
  if (!limits.ok) return <Unreadable error={limits.error} />;
  const by = (id: string) => limits.value.accountLimits.find((l) => l.id === id);
  const perTrade = by('per_trade');
  const day = by('day');
  const leverage = by('leverage');
  const parts: ReactNode[] = [];
  if (perTrade?.paise !== undefined)
    parts.push(
      <span key="t">
        <MoneyText paise={perTrade.paise} whole /> a trade
      </span>,
    );
  if (day?.paise !== undefined)
    parts.push(
      <span key="d">
        <MoneyText paise={day.paise} whole /> a day
      </span>,
    );
  if (leverage?.value !== undefined) parts.push(<span key="l">{leverage.value} at most</span>);
  if (parts.length === 0) return <span>Your limits apply.</span>;
  return (
    <span>
      Your limits apply:{' '}
      {parts.flatMap((part, i) => (i === 0 ? [part] : [<span key={`s${i}`}>, </span>, part]))}
    </span>
  );
}

function RunningNow({ limits }: { limits: Read<LimitsResponse> }) {
  return (
    <section id="running" aria-label="Running now" className="panel mb-[18px] p-5">
      <h2 className="font-display text-xl font-semibold">Running now</h2>
      {!limits.ok ? (
        <div className="mt-2">
          <Unreadable error={limits.error} />
        </div>
      ) : limits.value.runs.length === 0 ? (
        <p className="text-fg-2 mt-2 text-sm">
          Nothing is running for you.{' '}
          {AGENT_OPEN
            ? 'Pick one of the three below to start.'
            : 'Pick a rule or a strategy below to start.'}
        </p>
      ) : (
        <>
          {limits.value.runs.every((run) => run.ended === true) ? (
            <p className="text-fg-2 mt-2 text-sm">
              Nothing is running for you. These have ended, and still have a trade open.
            </p>
          ) : null}
          <ul aria-label="Running now" className="mt-3 grid gap-2.5 lg:grid-cols-2">
            {limits.value.runs.map((run) => (
              <RunningRow key={run.id} run={run} />
            ))}
          </ul>
        </>
      )}
    </section>
  );
}

function Group({
  id,
  icon,
  iconTone,
  title,
  madeBy,
  may,
  limits,
  href,
  cta,
  children,
}: {
  id: string;
  icon: string;
  iconTone: string;
  title: string;
  madeBy: string;
  may: string;
  limits: Read<LimitsResponse>;
  href: string;
  cta: string;
  children: ReactNode;
}) {
  return (
    <li>
      <section
        aria-label={title}
        id={id}
        className="panel hover:shadow-lift flex h-full flex-col gap-3.5 p-5 transition-[box-shadow,transform] duration-200 hover:-translate-y-0.5"
      >
        <div className="flex items-center gap-3">
          <span
            aria-hidden="true"
            className={`rounded-kisa grid size-11 shrink-0 place-items-center text-xl ${iconTone}`}
          >
            {icon}
          </span>
          <div className="min-w-0">
            <h2 className="font-display text-xl font-semibold leading-tight">{title}</h2>
            <p className="text-fg-3 text-xs font-semibold">{madeBy}</p>
          </div>
        </div>
        <dl className="text-fg-2 grid gap-1.5 text-[13px] leading-relaxed">
          <div>
            <dt className="text-fg-3 inline text-xs font-semibold uppercase tracking-[0.06em]">
              It may{' '}
            </dt>
            <dd className="inline">{may}</dd>
          </div>
          <div>
            <dt className="text-fg-3 inline text-xs font-semibold uppercase tracking-[0.06em]">
              Limits{' '}
            </dt>
            <dd className="inline">
              <LimitsLine limits={limits} />
            </dd>
          </div>
        </dl>
        <div className="bg-bg rounded-kisa px-3.5 py-3 text-sm">{children}</div>
        <Link
          href={href}
          className="text-link hover:text-link-hover mt-auto inline-flex min-h-11 items-center text-sm font-semibold"
        >
          {cta} →
        </Link>
      </section>
    </li>
  );
}

function Row({ children, aside }: { children: ReactNode; aside?: ReactNode }) {
  return (
    <li className="border-line-faint flex items-center justify-between gap-2 border-t border-dashed py-1.5 first:border-t-0">
      <span className="min-w-0">{children}</span>
      {aside === undefined ? null : <span className="shrink-0">{aside}</span>}
    </li>
  );
}

/** Draft, tested, running or paused: where one of his rules stands. */
function ruleState(rule: MyRule): {
  label: string;
  tone: 'protected' | 'warning' | 'neutral';
  note?: string;
} {
  if (rule.running)
    return rule.runStatus === 'paused'
      ? { label: 'Paused', tone: 'warning' }
      : { label: 'Running', tone: 'protected' };
  if (rule.gateStatus === 'passed') return { label: 'Tested', tone: 'neutral' };
  return {
    label: 'Draft',
    tone: 'neutral',
    note:
      rule.gateStatus === 'stale'
        ? 'Test again'
        : rule.gateStatus === 'did_not_pass'
          ? 'Did not pass its test'
          : 'Not tested yet',
  };
}

export default async function AutomatePage() {
  const hub = await getAutomateHub();
  const { limits, rules, marketplace, agent, positions, agentOn } = hub;

  const agentRuns = runsOf(limits, 'agent');
  const strategyRuns = runsOf(limits, 'strategy');
  const ready = marketplace.ok
    ? marketplace.value.strategies.filter((s) => s.status === 'Listed')
    : [];
  // A rule of his that cannot run until it is tested (again).
  const waiting = rules.ok
    ? rules.value.find(
        (r) => !r.running && (r.gateStatus === 'not_run' || r.gateStatus === 'stale'),
      )
    : undefined;

  const owners = limits.ok
    ? marketOwners(limits.value.runs, positions.ok ? positions.value.map((p) => p.displayName) : [])
    : null;

  return (
    <>
      <PageHead
        eyebrow="What runs for you"
        title="Automate"
        aside={<ScreenTour tourKey="automate" steps={TOUR} />}
      >
        {AGENT_OPEN
          ? 'Rules you wrote, strategies we tested, and the event agent. Every trade has a stop and passes the same checks. You choose whether a rule or strategy asks you first; the agent always does.'
          : 'Rules you wrote and strategies we tested. Every trade has a stop and passes the same checks. You choose whether a rule or strategy asks you first.'}
      </PageHead>

      <RunningNow limits={limits} />

      <ul id="groups" className="grid gap-[18px] lg:grid-cols-3">
        <Group
          id="group-rules"
          icon="✎"
          iconTone="bg-kisa-soft text-kisa-deep"
          title="Your rules"
          madeBy="You wrote it in Chat"
          may="Trade when your words come true, once the rule has been tested on history. It asks you each time or places it for you: your choice when you switch it on."
          limits={limits}
          href="/rules"
          cta="Your rules"
        >
          {!rules.ok ? (
            <Unreadable error={rules.error} />
          ) : rules.value.length === 0 ? (
            <p className="text-fg-2 text-[13px]">You have not written a rule yet.</p>
          ) : (
            <ul>
              {rules.value.slice(0, 4).map((rule) => {
                const st = ruleState(rule);
                return (
                  <Row key={rule.ruleId} aside={<Pill tone={st.tone}>{st.label}</Pill>}>
                    <b className="font-semibold">{rule.name}</b>{' '}
                    <span className="text-fg-3 num text-xs">v{rule.version}</span>
                    <span className="text-fg-3 block text-xs">
                      {rule.instrument}
                      {st.note === undefined ? '' : ` · ${st.note}`}
                    </span>
                  </Row>
                );
              })}
              {rules.value.length > 4 ? (
                <Row>
                  <span className="text-fg-3 text-xs">
                    and <span className="num">{rules.value.length - 4}</span> more
                  </span>
                </Row>
              ) : null}
            </ul>
          )}
        </Group>

        <Group
          id="group-strategies"
          icon="◎"
          iconTone="bg-info-bg text-link"
          title="Ready-made strategies"
          madeBy="Fortitude tested it"
          may="Trade by its written rules once you switch it on with a budget. It asks you each time or places it for you: your choice when you switch it on."
          limits={limits}
          href="/strategies"
          cta="Browse strategies"
        >
          {strategyRuns.length > 0 ? (
            <ul>
              {strategyRuns.map((run) => (
                <Row key={run.id} aside={<RunPill run={run} />}>
                  <b className="font-semibold">{run.name}</b>
                  <span className="text-fg-3 block text-xs">{run.instrument}</span>
                </Row>
              ))}
            </ul>
          ) : !limits.ok ? (
            <Unreadable error={limits.error} />
          ) : (
            <p className="text-fg-2 text-[13px]">None switched on.</p>
          )}
          {marketplace.ok ? (
            <p className="text-fg-3 mt-2 text-xs">
              {ready.length === 0 ? (
                'None on offer yet.'
              ) : (
                <>
                  <span className="num">{ready.length}</span> ready to switch on.
                </>
              )}
              {ready.some((s) => s.backtestedOnly === true) ? (
                <span className="text-amber block font-semibold">
                  Some are backtested only, not yet quality-checked.
                </span>
              ) : null}
            </p>
          ) : (
            <div className="mt-2">
              <Unreadable error={marketplace.error} />
            </div>
          )}
        </Group>

        <Group
          id="group-agent"
          icon="◷"
          iconTone="bg-warn-bg text-amber"
          title="Event agent"
          madeBy={AGENT_OPEN ? 'It watches the calendar' : 'It will watch the calendar'}
          may="Around big scheduled events, lay out each outcome in rupees, then propose a trade, a hedge or nothing. You slide each one."
          limits={limits}
          href="/agent"
          cta={AGENT_OPEN ? 'Your agent' : 'What it will do'}
        >
          {!AGENT_OPEN ? (
            <p className="text-fg-2 text-[13px]">
              <Pill tone="neutral">Coming soon</Pill>
              <span className="mt-1.5 block">You can&rsquo;t switch it on yet.</span>
            </p>
          ) : !agent.ok ? (
            <Unreadable error={agent.error} />
          ) : !agentOn ? (
            <p className="text-fg-2 text-[13px]">Not switched on.</p>
          ) : (
            <ul>
              <Row aside={<RunPill run={agentRuns[0]} />}>
                <b className="font-semibold">
                  {agent.value.instruments
                    .map((id) => agent.value.instrumentNames[id] ?? id)
                    .join(', ') || 'Your agent'}
                </b>
                <span className="text-fg-3 block text-xs">
                  {agent.value.approvalNote ?? 'You confirm each trade, always.'}
                  {agent.value.expiresAt === null
                    ? null
                    : ` · ends ${istDay(agent.value.expiresAt)}`}
                </span>
              </Row>
            </ul>
          )}
          {agent.ok && agentOn && agent.value.nextEventNote !== undefined ? (
            <p className="text-fg-3 mt-2 text-xs">{agent.value.nextEventNote}</p>
          ) : null}
        </Group>
      </ul>

      {waiting === undefined ? null : (
        <div
          role="note"
          aria-label="Waiting for you"
          className="bg-warn-bg rounded-kisa mt-5 flex flex-wrap items-center gap-3 px-[18px] py-3.5 text-sm"
        >
          <KisaFace size={28} className="shrink-0" />
          <p className="min-w-0 flex-1">
            <b>{waiting.name} is waiting for you.</b>{' '}
            {waiting.gateStatus === 'stale'
              ? 'Its last test is too old to trust, so it has to be tested again before it can run.'
              : 'It has not been tested on history yet, and nothing runs until it has.'}
          </p>
          <Link
            href={`/rules/${waiting.ruleId}`}
            className="border-line-strong bg-raised hover:bg-hover inline-flex min-h-11 items-center rounded-full border px-4 text-sm font-semibold"
          >
            Check it
          </Link>
        </div>
      )}

      <section id="one-path" aria-label={WAYS_IN} className="mt-9">
        <p className="text-fg-3 text-xs font-semibold uppercase tracking-[0.08em]">
          How they all end
        </p>
        <h2 className="font-display mt-1 text-2xl font-semibold">{WAYS_IN}</h2>
        <ol className="mt-4 grid gap-2 lg:grid-cols-5">
          {FLOW.map((step, i) => (
            <li key={step.title} className="flex flex-col items-stretch gap-2 lg:flex-row">
              <div
                className={`rounded-kisa text-fg-2 flex-1 border px-3.5 py-3 text-[13px] ${
                  step.tone === 'src'
                    ? 'bg-hover border-line'
                    : step.tone === 'you'
                      ? 'bg-raised border-fg border-[1.5px]'
                      : 'bg-raised border-line'
                }`}
              >
                <b className="text-fg mb-0.5 block text-sm">{step.title}</b>
                {step.body}
              </div>
              {i === FLOW.length - 1 ? null : (
                <span aria-hidden="true" className="text-fg-3 self-center text-lg">
                  <span className="lg:hidden">↓</span>
                  <span className="hidden lg:inline">→</span>
                </span>
              )}
            </li>
          ))}
        </ol>
        <div className="bg-kisa-soft rounded-kisa mt-4 flex items-start gap-3.5 px-[18px] py-4 text-[15px]">
          <KisaFace size={40} className="shrink-0" />
          <p>
            <b>I never place anything.</b> Whichever way you pick, it ends in the same trade card,
            the same risk checks and the same paper account. I write things down, explain them and
            say what a choice costs. A trade needs your slide, unless you told that strategy or rule
            to place trades for you.
          </p>
        </div>
      </section>

      <section id="owners" aria-label="Who is trading what" className="mt-9">
        <div className="flex flex-wrap items-end justify-between gap-2">
          <div>
            <p className="text-fg-3 text-xs font-semibold uppercase tracking-[0.08em]">
              One owner per market
            </p>
            <h2 className="font-display mt-1 text-2xl font-semibold">Who is trading what</h2>
          </div>
          <Link
            href="/limits"
            className="text-link hover:text-link-hover inline-flex min-h-11 items-center text-sm font-semibold"
          >
            Your limits →
          </Link>
        </div>
        <p className="text-fg-2 mt-1 max-w-2xl text-sm">
          Only one thing at a time may trade each market, so two of them never pile into the same
          position.
        </p>
        {owners === null ? (
          <div className="mt-3">
            <Unreadable error={limits.ok ? null : limits.error} />
          </div>
        ) : owners.length === 0 ? (
          <p className="panel text-fg-2 mt-3.5 px-5 py-4 text-sm">
            Nothing is trading any market right now:{' '}
            {AGENT_OPEN ? 'no rule, strategy or agent is on' : 'no rule or strategy is on'}, and you
            have no open trade.
          </p>
        ) : (
          <ul className="mt-3.5 grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
            {owners.map((owner) => (
              <li
                key={`${owner.market}-${owner.kind}-${owner.who}`}
                className="rounded-kisa border-line bg-raised flex items-center gap-3 border p-3"
              >
                <AssetBadge instrument={owner.market} className="size-9" />
                <span className="min-w-0">
                  <span className="block truncate text-sm font-semibold">{owner.who}</span>
                  <span className="text-fg-3 block text-xs">
                    {owner.market} · {ownerLabel(owner.kind)}
                    {owner.paused ? ' · paused' : ''}
                  </span>
                </span>
              </li>
            ))}
          </ul>
        )}
        {owners !== null && !positions.ok ? (
          <p className="text-fg-3 mt-2 text-xs">
            Your own open trades could not be read, so markets you trade by hand are not shown.
          </p>
        ) : null}
      </section>
    </>
  );
}
