import Link from 'next/link';

import { notFound } from 'next/navigation';

import { Callout } from '@fortitude/ui';

import { ApiState } from '@/components/api-state';
import { SwitchOnForm } from '@/components/marketplace/switch-on-form';
import { RunControls } from '@/components/rules/run-controls';
import { PageHead } from '@/components/automate/page-head';
import { rulesSwitchOnPath } from '@/lib/api/browser';
import { getRule, getRuleSwitchOn } from '@/lib/api/server';
import { ApiError } from '@/lib/api/transport';
import { unstable_rethrow } from 'next/navigation';

export const metadata = { title: 'Run on paper · Fortitude' };

export const instant = false;

/**
 * "Run on paper" for one of his own rules (spec 08: it opens Module 7's
 * switch-on, S19). The same form, the same K1 ceilings and the same choice
 * of who places each trade (D14).
 *
 * All of it is real. The gate decision comes from `GET /v1/rules/{rule_id}`
 * and the figures from `GET /v1/rules/{rule_id}/switch-on`, which works them
 * out from his paper account; the form re-prices against the rule's own route,
 * and the slide signs there (`confirm: true`): the server re-checks the gate,
 * the K1 ceilings, STOP and who owns the market, then signs the mandate and
 * starts the run the way he chose - or refuses with one sentence, shown as sent.
 *
 * A rule already on (running or paused) shows Pause or Resume instead of a
 * second form: one rule, one run.
 */
export default async function RunRulePage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  const crumbs = [
    { href: '/automate', label: 'Automate' },
    { href: '/rules', label: 'Your rules' },
    { href: `/rules/${encodeURIComponent(id)}`, label: 'This rule' },
  ];
  const named = (name: string) => [
    ...crumbs.slice(0, 2),
    { href: `/rules/${encodeURIComponent(id)}`, label: name },
  ];
  let result: Awaited<ReturnType<typeof getRule>>;
  let defaults: Awaited<ReturnType<typeof getRuleSwitchOn>>;
  try {
    [result, defaults] = await Promise.all([getRule(id), getRuleSwitchOn(id)]);
  } catch (error) {
    unstable_rethrow(error);
    if (error instanceof ApiError && (error.status === 404 || error.status === 422)) notFound();
    return (
      <>
        <PageHead crumbs={crumbs} title="Run on paper" />
        <ApiState error={error} />
      </>
    );
  }

  if (result.runStatus !== null) {
    return (
      <>
        <PageHead crumbs={named(result.name)} current="Run on paper" title={`Run ${result.name}`} />
        <div className="flex max-w-xl flex-col gap-4">
          <RunControls ruleId={id} status={result.runStatus} />
          <Link href={`/rules/${id}`} className="text-link hover:text-link-hover text-sm">
            Back to the results
          </Link>
        </div>
      </>
    );
  }

  if (!result.canRunOnPaper) {
    return (
      <>
        <PageHead crumbs={named(result.name)} current="Run on paper" title={`Run ${result.name}`} />
        <div className="flex max-w-xl flex-col gap-4">
          <Callout tone="warning">{result.runBlockReason ?? 'This rule cannot run yet.'}</Callout>
          <Link href={`/rules/${id}`} className="text-link hover:text-link-hover text-sm">
            Back to the results
          </Link>
        </div>
      </>
    );
  }

  return (
    <>
      <PageHead crumbs={named(result.name)} current="Run on paper" title={`Run ${result.name}`}>
        Version {result.version}, on {result.instrument}. You can stop it at any time.
      </PageHead>
      <SwitchOnForm
        defaults={defaults}
        strategyName={result.name}
        previewPath={rulesSwitchOnPath(id)}
        signPath={rulesSwitchOnPath(id)}
      />
    </>
  );
}
