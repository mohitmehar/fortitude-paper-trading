import { notFound } from 'next/navigation';

import { Pill } from '@fortitude/ui';

import { ApiState } from '@/components/api-state';
import { PageHead } from '@/components/automate/page-head';
import { ScreenTour } from '@/components/automate/screen-tour';
import { BacktestRequest } from '@/components/rules/backtest-request';
import { BacktestResults, SectionHead } from '@/components/rules/backtest-results';
import { SavedReadbackSection } from '@/components/rules/saved-readback';
import type { GateStatus } from '@/lib/wire/rules';
import { Composer } from '@/components/rules/composer';
import { RunControls } from '@/components/rules/run-controls';
import { getRule } from '@/lib/api/server';
import { ApiError } from '@/lib/api/transport';
import { unstable_rethrow } from 'next/navigation';

export const metadata = { title: 'Rule results · Fortitude' };

export const instant = false;

const CRUMBS = [
  { href: '/automate', label: 'Automate' },
  { href: '/rules', label: 'Your rules' },
];

const GATE_CHIP: Record<GateStatus, string> = {
  passed: 'passed its test',
  did_not_pass: 'did not pass its test',
  not_run: 'not tested yet',
  stale: 'needs testing again',
};

const TOUR = [
  {
    el: '#readback',
    text: 'This is your rule as I read it, one card per case. Code writes every line from what you confirmed; I only wrote the case names.',
  },
  {
    el: '#test',
    text: 'How this rule would have gone on history, the whole rule first and then each case. Worst month and deepest fall come before the return.',
  },
  {
    el: '#versions',
    text: 'Every change you make is a new version. The one running never changes by itself.',
  },
  {
    el: '#run',
    text: 'Only a version that passed its test can run on paper. You choose whether it asks you before each trade or places them for you.',
  },
];

/**
 * S21 (P3), from `GET /v1/rules/{rule_id}`: results split by case, the safety
 * check, the versions, and running it on paper.
 *
 * The api recomputes nothing here - it reads what the backtest stored - so
 * neither does this page. `whole` arrives null for a rule that has never been
 * tested, and `BacktestResults` says so instead of drawing zeros. The three
 * actions on it are all the server's: ask for a backtest
 * (`POST .../backtest`), save the next version (`POST .../versions`, through
 * the composer), and pause or resume a run that is on.
 */
export default async function RuleResultsPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  let result: Awaited<ReturnType<typeof getRule>>;
  try {
    result = await getRule(id);
  } catch (error) {
    unstable_rethrow(error);
    if (error instanceof ApiError && (error.status === 404 || error.status === 422)) notFound();
    return (
      <>
        <PageHead crumbs={CRUMBS} title="Rule results" />
        <ApiState error={error} />
      </>
    );
  }

  const needsTest = result.gateStatus === 'not_run' || result.gateStatus === 'stale';
  const readback = result.readback;
  const sections = [
    ...(readback === null ? [] : [['#readback', 'Read-back']]),
    ['#test', 'Test'],
    ['#versions', 'Versions'],
    ['#run', 'Run on paper'],
  ];
  const edit = (
    <details className="group">
      <summary className="text-link hover:text-link-hover inline-flex min-h-11 cursor-pointer items-center text-sm font-semibold">
        Change this rule
      </summary>
      <div className="mt-3 max-w-2xl">
        <Composer ruleId={result.ruleId} />
      </div>
    </details>
  );

  return (
    <>
      <PageHead
        crumbs={CRUMBS}
        title={result.name}
        aside={<ScreenTour tourKey="rule" steps={TOUR} />}
        below={
          <>
            {result.runStatus === 'running' ? (
              <Pill tone="protected">
                <span className="num">v{result.version}</span> running on paper
              </Pill>
            ) : result.runStatus === 'paused' ? (
              <Pill tone="warning">
                <span className="num">v{result.version}</span> paused
              </Pill>
            ) : (
              <Pill tone="neutral">
                <span className="num">v{result.version}</span> · {GATE_CHIP[result.gateStatus]}
              </Pill>
            )}
            <Pill tone="neutral">{result.instrument}</Pill>
          </>
        }
      />

      <nav aria-label="On this page" className="-mt-2 mb-8 flex flex-wrap gap-2">
        {sections.map(([href, label], i) => (
          <a
            key={href}
            href={href}
            className="border-line-strong bg-raised hover:bg-hover text-fg-2 inline-flex min-h-11 items-center whitespace-nowrap rounded-full border px-4 text-[13px] font-medium"
          >
            <span className="num">{i + 1}</span>&nbsp;·&nbsp;{label}
          </a>
        ))}
      </nav>

      <BacktestResults
        result={result}
        readbackSlot={
          readback === null ? undefined : (
            <SavedReadbackSection
              readback={readback}
              heading={
                <SectionHead
                  n={1}
                  title="How I read it"
                  aside="One card per case · rendered from your rule, not written by me"
                />
              }
              after={edit}
            />
          )
        }
        testSlot={
          needsTest ? (
            <BacktestRequest
              ruleId={result.ruleId}
              version={result.version}
              label={`Test version ${result.version} on history`}
            />
          ) : undefined
        }
        editSlot={readback === null ? edit : undefined}
        runSlot={
          result.runStatus === null ? undefined : (
            <RunControls ruleId={result.ruleId} status={result.runStatus} />
          )
        }
      />
    </>
  );
}
