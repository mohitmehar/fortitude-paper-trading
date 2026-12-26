import Link from 'next/link';
import type { ReactNode } from 'react';

import { Callout, Pill } from '@fortitude/ui';

import { istDay } from '../automate/dates';
import { WorstBeforeBest } from '../marketplace/worst-before-best';
import type { CaseResult, RuleBacktestResponse } from '../../lib/wire/rules';

/**
 * S21: how the rule would have gone, split by case, then the versions, then
 * running it on paper (P3, L1, L2; design `docs/design/kisa/rule.html`).
 *
 * The whole rule first, then one block per case, and in every block the same
 * order: **worst month, deepest fall, then return after fees and funding**
 * (rule 5). A case with under 10 trades says "Too few trades to judge" instead
 * of letting him read a win rate off seven trades.
 *
 * "Run on paper" is hidden, not greyed, when the gate did not pass: the reason
 * stands in its place, because a disabled button implies a way through.
 *
 * Slots, filled by the page so this stays renderable in a unit test:
 * `testSlot` (ask for a backtest), `editSlot` (the composer, making the next
 * version), `runSlot` (pause or resume, when the rule is already on - it then
 * stands where "Run on paper" would).
 *
 * Left out of the design, for want of data: a test per older version ("See its
 * test" - only the newest version's backtest is sent). The read-back of the
 * saved rule is `readbackSlot` (`SavedReadbackSection`).
 */

export function SectionHead({ n, title, aside }: { n: number; title: string; aside?: ReactNode }) {
  return (
    <div className="mb-3 flex flex-wrap items-center gap-x-3 gap-y-1">
      <span
        aria-hidden="true"
        className="bg-fg grid size-7 place-items-center rounded-full text-[13px] font-bold text-white"
      >
        {n}
      </span>
      <h2 className="font-display text-xl font-semibold">{title}</h2>
      {aside === undefined ? null : <span className="text-fg-3 text-[13px]">{aside}</span>}
    </div>
  );
}

function CaseBlock({ result, heading }: { result: CaseResult; heading: 'h3' | 'h4' }) {
  const Heading = heading;
  return (
    <section className="rounded-kisa border-line-strong bg-raised border p-4">
      <div className="mb-3 flex flex-wrap items-center gap-2">
        <Heading className="text-base font-semibold">{result.label}</Heading>
        {result.tooFewTrades ? <Pill tone="warning">Too few trades to judge</Pill> : null}
      </div>
      <WorstBeforeBest
        layout="card"
        worstMonthPaise={result.worstMonthPaise}
        deepestFallPaise={result.deepestFallPaise}
        returnPaise={result.returnPaise}
      />
      <p className="text-fg-2 mt-3 text-[13px]">
        {result.winRate} · held <span className="num">{result.averageHold}</span> on average
        {result.skippedSignals > 0 ? (
          <>
            {' '}
            · <span className="num">{result.skippedSignals}</span> signals skipped while another
            case held the position
          </>
        ) : null}
      </p>
    </section>
  );
}

const GATE_WORDS = {
  passed: 'Passed',
  did_not_pass: 'Did not pass',
  not_run: 'Not tested yet',
  stale: 'Needs testing again',
} as const;

export function BacktestResults({
  result,
  testSlot,
  editSlot,
  runSlot,
  readbackSlot,
}: {
  result: RuleBacktestResponse;
  testSlot?: ReactNode;
  editSlot?: ReactNode;
  runSlot?: ReactNode;
  /** Section 1, "How I read it", when the page has it; the rest number on from it. */
  readbackSlot?: ReactNode;
}) {
  const passed = result.gateStatus === 'passed';
  const first = readbackSlot === undefined ? 1 : 2;

  return (
    <div className="flex flex-col gap-10">
      {readbackSlot}
      <section id="test" aria-label="Tested on history" className="scroll-mt-24">
        <SectionHead
          n={first}
          title="Tested on history"
          aside={<span className="num">version {result.version}</span>}
        />
        <div className="flex flex-col gap-4">
          {result.neverTriggered === undefined ? null : (
            <Callout tone="warning">{result.neverTriggered}</Callout>
          )}

          {result.whole === null ? (
            // `rules.get_rule` sends no figures at all before the backtest has
            // run, and `run_block_reason` says what to do. A row of zeros here
            // would read as a rule that made nothing rather than one never tested.
            <Callout tone="warning">
              {result.runBlockReason ?? 'Run the backtest and safety check first.'}
            </Callout>
          ) : (
            <CaseBlock result={result.whole} heading="h3" />
          )}

          {testSlot}

          {result.cases.length === 0 ? null : (
            <section>
              <h3 className="text-fg-2 mb-2.5 text-sm font-semibold">Each case on its own</h3>
              <div className="flex flex-col gap-3">
                {result.cases.map((c) => (
                  <CaseBlock key={c.caseId} result={c} heading="h4" />
                ))}
              </div>
            </section>
          )}

          <section
            aria-label="Safety check"
            className={`rounded-kisa border p-4 ${
              passed ? 'border-protected-line bg-protected-bg' : 'border-warn-line bg-warn-bg'
            }`}
          >
            <div className="flex flex-wrap items-center gap-2">
              <h3 className="text-base font-semibold">Safety check</h3>
              <Pill tone={passed ? 'protected' : 'warning'}>
                {GATE_WORDS[result.gateStatus] ?? result.gateStatus}
              </Pill>
            </div>
            {result.robustnessLines.length === 0 ? null : (
              <ul className={`mt-2 flex flex-col gap-1 text-[13px] ${passed ? '' : 'text-amber'}`}>
                {result.robustnessLines.map((line) => (
                  <li key={line}>{line}</li>
                ))}
              </ul>
            )}
            <p className="text-fg-3 mt-3 text-xs">
              {result.period ?? 'not tested yet'} · {result.sourceTag ?? 'no source yet'}
            </p>
            <p className="text-fg-3 mt-1 text-xs">
              Past results with costs included. They are not a forecast.
            </p>
          </section>
        </div>
      </section>

      <section id="versions" aria-label="Versions" className="scroll-mt-24">
        <SectionHead n={first + 1} title="Versions" aside="Every change makes a new version." />
        <ol className="panel flex flex-col px-4 py-1 sm:px-5">
          {result.versions.map((v) => (
            <li
              key={v.version}
              className="border-line grid grid-cols-[auto_1fr] gap-3 border-b py-4 last:border-b-0"
            >
              <span
                className={`num grid h-8 min-w-10 place-items-center rounded-full px-2 text-[13px] font-bold ${
                  v.running ? 'bg-protected-bg text-up' : 'bg-hover text-fg-2'
                }`}
              >
                v{v.version}
              </span>
              <div className="min-w-0">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="text-fg-2 text-[13px]">
                    {istDay(v.createdAt)} ·{' '}
                    {v.createdBy === 'user' ? 'your edit' : 'from your first read-back'}
                  </span>
                  {v.running ? <Pill tone="protected">Running</Pill> : null}
                  {v.gateStatus === 'passed' ? null : (
                    <Pill tone="warning">
                      {v.gateStatus === 'not_run'
                        ? 'Not tested yet'
                        : 'Did not pass the safety check'}
                    </Pill>
                  )}
                </div>
                {v.changes.length === 0 ? (
                  <p className="text-fg-3 mt-1 text-[13px]">The first version.</p>
                ) : (
                  <ul className="mt-1.5 flex flex-col gap-1 text-[13px]">
                    {v.changes.map((change) => (
                      <li key={change.text}>{change.text}</li>
                    ))}
                  </ul>
                )}
              </div>
            </li>
          ))}
        </ol>
        <p className="text-fg-3 mt-2.5 text-[13px]">
          A running version never changes by itself. It keeps going on the version you confirmed
          until you switch it on again.
        </p>
        {editSlot === undefined ? null : <div className="mt-4">{editSlot}</div>}
      </section>

      <section id="run" aria-label="Running it on paper" className="scroll-mt-24">
        <SectionHead n={first + 2} title="Run on paper" aside="Practice money · live prices" />
        {runSlot !== undefined ? (
          runSlot
        ) : result.canRunOnPaper ? (
          <div className="panel flex flex-col gap-4 p-4 sm:p-5">
            <p className="text-fg-3 text-xs font-semibold uppercase tracking-[0.06em]">
              Who places each trade
            </p>
            <div className="grid gap-3 sm:grid-cols-2">
              <div className="rounded-kisa border-line bg-hover border p-3.5 text-[13px]">
                <b className="mb-0.5 block text-sm">Ask me each time</b>
                <span className="text-fg-2">
                  You get an alert for each signal, and nothing is placed until you slide.
                </span>
              </div>
              <div className="rounded-kisa border-line bg-hover border p-3.5 text-[13px]">
                <b className="mb-0.5 block text-sm">Place trades for me</b>
                <span className="text-fg-2">
                  It places paper trades by itself, inside the limits you sign, always with a stop.
                </span>
              </div>
            </div>
            <div className="flex flex-wrap items-center gap-4">
              <p className="text-fg-2 min-w-0 flex-1 text-sm">
                Version <span className="num">{result.version}</span> passed its test. Pick one of
                these, set its budget and limits, then slide to switch it on.
              </p>
              <Link
                href={`/rules/${result.ruleId}/run`}
                className="rounded-control bg-accent inline-flex min-h-11 items-center justify-center px-5 text-sm font-medium text-white"
              >
                Run on paper
              </Link>
            </div>
          </div>
        ) : (
          <Callout tone="warning">
            {result.runBlockReason ?? 'This rule cannot run yet.'} You can edit it and test again.
          </Callout>
        )}
      </section>
    </div>
  );
}
