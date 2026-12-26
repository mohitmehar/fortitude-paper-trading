import Link from 'next/link';

import { Pill, type PillTone } from '@fortitude/ui';

import { ApiState } from '@/components/api-state';
import { AssetBadge } from '@/components/automate/asset-badge';
import { istDay } from '@/components/automate/dates';
import { PageHead } from '@/components/automate/page-head';
import { ScreenTour } from '@/components/automate/screen-tour';
import { Composer } from '@/components/rules/composer';
import { NewRuleButton } from '@/components/rules/new-rule-button';
import { getRulesPage } from '@/lib/api/server';
import type { MyRule } from '@/lib/wire/rules';
import { unstable_rethrow } from 'next/navigation';

export const metadata = { title: 'My rules · Fortitude' };

export const instant = false;

/**
 * S20, the composer (P1, P2), with his existing rules beside it so S21 is one
 * tap away (design: `docs/design/kisa/rules.html`).
 *
 * The list is `GET /v1/rules`, which answers each rule's newest version and
 * that version's gate. Nothing on the row is worked out here: whether a rule
 * may run, and the sentence saying why not, come from the server, which reads
 * the same stored backtest S21 reads.
 *
 * Each row says its case count, the bars it checks and whether its run is on
 * or paused, all from the list. Left out of the design, for want of data: "₹400
 * a trade" and "v4 waits for you: 1 amber value" (a saved version cannot hold
 * an amber value, and the list sends no risk).
 *
 * "What I can read today" is the parser's own `supported_summary`, sent with
 * the list, rather than the design's hand-written bullets: a second list here
 * could drift from what the parser really reads.
 */

const GATE: Record<MyRule['gateStatus'], { label: string; tone: PillTone }> = {
  not_run: { label: 'Not tested yet', tone: 'neutral' },
  passed: { label: 'Passed its test', tone: 'protected' },
  did_not_pass: { label: 'Did not pass', tone: 'warning' },
  stale: { label: 'Needs testing again', tone: 'warning' },
};

const TOUR = [
  {
    el: '[aria-label="Write a rule with Kisa"]',
    text: 'Type a rule the way you would say it. I read it back one line at a time, and anything I filled in is amber until you tap it.',
  },
  {
    el: '[aria-label="Rules you have already written"]',
    text: 'Your saved rules. Each one is tested on history before it can run, and every change makes a new version.',
  },
  {
    text: 'I never place anything. A rule you switch on asks you before each trade, or places it for you if you chose that. Each trade has a stop and passes the same checks.',
  },
];

/** "2 cases · checks hourly · running on paper", from what the list sent. */
function meta(rule: MyRule): string {
  const parts: string[] = [];
  if (rule.cases !== null) parts.push(`${rule.cases} ${rule.cases === 1 ? 'case' : 'cases'}`);
  else parts.push(rule.instrument);
  if (rule.timeframe !== null) parts.push(`checks ${rule.timeframe}`);
  if (rule.runStatus === 'running') parts.push('running on paper');
  else if (rule.runStatus === 'paused') parts.push('paused by you');
  else parts.push(`written ${istDay(rule.createdAt)}`);
  return parts.join(' · ');
}

function RuleRow({ rule }: { rule: MyRule }) {
  const gate = GATE[rule.gateStatus] ?? { label: rule.gateStatus, tone: 'neutral' as const };
  return (
    <li className="border-line border-b last:border-b-0">
      <Link
        href={`/rules/${rule.ruleId}`}
        className="group grid min-h-11 grid-cols-[auto_1fr_auto] items-center gap-3.5 py-4"
      >
        <AssetBadge instrument={rule.instrument} />
        <span className="min-w-0">
          <span className="flex flex-wrap items-baseline gap-x-1.5">
            <b className="group-hover:text-link text-[15px] font-semibold">{rule.name}</b>
            <span className="text-fg-3 num text-xs font-semibold">v{rule.version}</span>
          </span>
          <span className="text-fg-2 block text-[13px]">{meta(rule)}</span>
          {rule.running || rule.runBlockReason === undefined ? null : (
            <span className="text-amber mt-1 block text-xs font-semibold">
              {rule.runBlockReason}
            </span>
          )}
        </span>
        <span className="text-right">
          {rule.runStatus === 'paused' ? (
            <Pill tone="neutral">Paused</Pill>
          ) : rule.running ? (
            <Pill tone="protected">On paper</Pill>
          ) : (
            <Pill tone={gate.tone}>{gate.label}</Pill>
          )}
        </span>
      </Link>
    </li>
  );
}

export default async function RulesPage() {
  let rules: MyRule[] | null = null;
  let supportedSummary: string | null = null;
  let failure: unknown = null;
  try {
    ({ rules, supportedSummary } = await getRulesPage());
  } catch (error) {
    unstable_rethrow(error);
    failure = error;
  }

  return (
    <>
      <PageHead
        crumbs={[{ href: '/automate', label: 'Automate' }]}
        title="Your rules, in your words"
        current="Your own rules"
        aside={<ScreenTour tourKey="rules" steps={TOUR} />}
      >
        Type a rule the way you would say it. Kisa reads it back one line at a time and fills in
        anything you left out, in amber, for you to confirm.
      </PageHead>

      <div className="grid items-start gap-6 lg:grid-cols-[1.15fr_1fr]">
        <Composer />

        <section aria-label="Rules you have already written" className="min-w-0">
          <div className="mb-3 flex items-center justify-between gap-2">
            <h2 className="font-display text-lg font-semibold">Your rules</h2>
            <NewRuleButton />
          </div>
          {failure !== null ? (
            <ApiState error={failure} />
          ) : rules === null || rules.length === 0 ? (
            <div className="panel text-fg-2 px-5 py-6 text-sm">
              You have not written a rule yet. The one you write here will appear in this list.
            </div>
          ) : (
            <ul className="panel px-4 py-1 sm:px-5">
              {rules.map((rule) => (
                <RuleRow key={rule.ruleId} rule={rule} />
              ))}
            </ul>
          )}
          <p className="text-fg-3 mt-3 text-[13px]">
            Pausing a rule stops new trades. Stops on open trades always stay.
          </p>
          {supportedSummary === null ? null : (
            <section
              id="vocab"
              aria-label="What I can read today"
              className="rounded-kisa border-line mt-5 border px-5 py-4"
            >
              <p className="text-fg-3 text-xs font-semibold uppercase tracking-[0.06em]">
                What I can read today
              </p>
              <p className="text-fg-2 mt-2 text-sm">{supportedSummary}</p>
              <p className="text-fg-3 mt-2 text-[13px]">
                One market per rule. Every case needs a stop; if you don&apos;t give one, I propose
                one in amber.
              </p>
            </section>
          )}
        </section>
      </div>
    </>
  );
}
