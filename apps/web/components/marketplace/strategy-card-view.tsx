import Link from 'next/link';
import type { ReactNode } from 'react';

import { Callout, MoneyText } from '@fortitude/ui';

import { EquityCurveFigure } from './equity-curve';
import { SwitchOnSheet } from './switch-on-sheet';
import { WorstBeforeBest } from './worst-before-best';
import { Badge, CARD, Label } from '../agent/bits';
import { AssetBadge } from '../asset-badge';
import { KisaTip } from '../kisa-tip';
import type { StrategyCardResponse, SwitchOnDefaults } from '../../lib/wire/marketplace';

/**
 * S18, the strategy card (M2), on the design's two columns.
 *
 * The main column, top to bottom: the name and its status, **worst month,
 * deepest fall, then return**, the robustness lines in counts, the equity curve
 * with its deepest fall shaded, every rule in plain words with "Replicates" and
 * its source, the costs, and the safety check. The side column holds Switch on:
 * the sheet opens over the page, and the slide inside it is real.
 *
 * Every rule is visible with its source (principle 17). Nothing on this screen
 * says "best", "top" or "recommended", and `apps/web/tests/marketplace.test.tsx`
 * fails the build if one appears.
 *
 * The safety check is drawn from the card's own gate status: when it passed,
 * every check passed (that is what passing means); when it did not, the
 * server's lines name the checks that failed. Nothing is ticked that the server
 * did not say.
 *
 * Left out, because no endpoint sends it: the design's "You run this" panel,
 * the version switch and "v2 is available", the strategy's kind and
 * description, and how often it trades. `GET /v1/strategies/{slug}` says none
 * of them.
 */

const CHECKS = [
  'Makes money after costs',
  'Survives double costs',
  'At least 30 trades',
  'Holds up stretch by stretch',
  'Survives reshuffles',
] as const;

export function StrategyCardView({
  card,
  switchOn,
  tour,
}: {
  card: StrategyCardResponse;
  /** The server's starting figures. Given, Switch on opens the sheet; absent, it links. */
  switchOn?: SwitchOnDefaults;
  /** The "Show me around" chip, placed in the head card as the design does. */
  tour?: ReactNode;
}) {
  const passed = card.gateStatus === 'passed';
  const onPaper = card.status === 'Paper';
  const listed = card.status === 'Listed' || card.status === 'Watch';

  return (
    <div className="grid items-start gap-5 lg:grid-cols-[minmax(0,1fr)_360px]">
      <article className="flex min-w-0 flex-col gap-5">
        <section id="strategy-head" className={CARD}>
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div className="flex items-center gap-3.5">
              <AssetBadge instrument={card.instrument} size={52} />
              <div>
                <h1 className="text-[26px] font-bold leading-tight sm:text-[34px]">{card.name}</h1>
                <p className="text-fg-3 text-[13px]">{card.instrument} · paper only</p>
              </div>
            </div>
            {tour}
          </div>
          <div className="mt-3 flex flex-wrap gap-1.5">
            <Badge tone={listed ? 'safe' : onPaper ? 'warn' : 'risk'}>{card.statusLabel}</Badge>
            <Badge>
              v<span className="num">{card.version}</span>
            </Badge>
            <Badge>Paper · live prices</Badge>
          </div>
          {card.paperNote === undefined ? null : (
            <Callout tone="warning" className="mt-3">
              {card.paperNote} You can still switch it on: every trade here is paper.
            </Callout>
          )}
        </section>

        <section id="strategy-figures" aria-labelledby="how-it-did" className={CARD}>
          <h2 id="how-it-did">
            <Label>How it did, worst first</Label>
          </h2>
          <div className="mt-3">
            <WorstBeforeBest
              layout="frames"
              worstMonthPaise={card.worstMonthPaise}
              deepestFallPaise={card.deepestFallPaise}
              returnPaise={card.returnPaise}
            />
          </div>
          <p className="text-fg-3 mt-2.5 text-[13px]">{card.referenceLine}</p>
          <ul className={`mt-2 flex flex-col gap-1 text-sm ${passed ? 'text-fg' : 'text-amber'}`}>
            {card.robustnessLines.map((line) => (
              <li key={line}>{line}</li>
            ))}
          </ul>
          <p className="text-fg-3 mt-2.5 text-xs">{card.pastResultsLine}</p>
          <KisaTip
            id="strategy-coral-first"
            className="mt-4"
            title={
              <>
                <b>Read the coral numbers first.</b> They’re what this strategy actually put an
                account through.
              </>
            }
            reasons={[
              'Most people switch a strategy off in its worst month, right before it recovers',
              'If you can’t sit through that fall in rupees, the return never reaches you',
              'The return is real, but it came after the fall, not instead of it',
            ]}
            ack="Got it"
          />
        </section>

        {card.curve.points.length < 2 ? null : (
          <section aria-labelledby="curve-h" className={CARD}>
            <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
              <h2 id="curve-h">
                <Label>Account over the test, in rupees</Label>
              </h2>
              <span className="text-fg-3 flex items-center gap-1.5 text-xs">
                <span
                  aria-hidden="true"
                  className="bg-risk-band inline-block size-2.5 rounded-[3px] border border-[#f3c4ba]"
                />
                deepest fall
              </span>
            </div>
            <EquityCurveFigure curve={card.curve} />
          </section>
        )}

        <section id="strategy-rules" aria-labelledby="rules-h" className={CARD}>
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h2 id="rules-h" className="text-xl font-bold">
              Every rule, in plain words
            </h2>
            <Badge>
              v<span className="num">{card.version}</span>
            </Badge>
          </div>
          <ol className="mt-3 flex flex-col gap-2.5">
            {card.rules.map((rule, index) => (
              <li key={`${rule.kind}-${rule.text}`} className="flex gap-3 text-[15px]">
                <span
                  aria-hidden="true"
                  className="bg-paper-2 text-fg-2 num flex size-6 shrink-0 items-center justify-center rounded-full text-xs font-semibold"
                >
                  {index + 1}
                </span>
                <span>{rule.text}</span>
              </li>
            ))}
          </ol>
          <p className="border-kisa text-fg-2 mt-4 border-l-[3px] pl-3 text-[13px]">
            Replicates: {card.replicates.idea}{' '}
            <a
              href={card.replicates.url}
              rel="noreferrer noopener"
              target="_blank"
              className="text-link hover:text-link-hover underline"
            >
              Source
            </a>
          </p>
          <div className="mt-4 grid gap-2.5 sm:grid-cols-2">
            <div className="rounded-section bg-high px-3.5 py-3 text-sm">
              <Label>Trades</Label>
              <p className="mt-1">
                <span className="num">{card.trades}</span> trades in the test
              </p>
            </div>
            <div className="rounded-section bg-high px-3.5 py-3 text-sm">
              <Label>Tested on</Label>
              <p className="mt-1">{card.period}</p>
            </div>
          </div>
          <details className="border-line mt-4 border-t pt-3">
            <summary className="text-link hover:text-link-hover min-h-11 cursor-pointer text-sm font-semibold leading-[44px]">
              Costs and the fine print
            </summary>
            <dl className="m-0 mt-1 grid grid-cols-[minmax(0,1fr)_auto] gap-x-3 gap-y-2 text-sm">
              <dt className="text-fg-3">Fees and GST taken out</dt>
              <dd className="m-0 text-right font-semibold">
                <MoneyText paise={card.feesPaise} whole />
              </dd>
              <dt className="text-fg-3">Funding paid</dt>
              <dd className="m-0 text-right font-semibold">
                <MoneyText paise={card.fundingPaise} whole />
              </dd>
              <dt className="text-fg-3">Slippage, filled on the real order book</dt>
              <dd className="m-0 text-right font-semibold">
                <MoneyText paise={card.slippagePaise} whole />
              </dd>
              <dt className="text-fg-3">Leverage</dt>
              <dd className="m-0 text-right font-semibold">Set per trade, never above 5x</dd>
            </dl>
            {card.notes.map((note) => (
              <p key={note} className="text-fg-2 mt-2 text-[13px]">
                {note}
              </p>
            ))}
            <p className="text-fg-3 mt-3 text-xs">{card.stamp}</p>
          </details>
        </section>

        <section id="strategy-gate" aria-labelledby="gate-h" className={CARD}>
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h2 id="gate-h" className="text-xl font-bold">
              The safety check
            </h2>
            <Link href="/strategies#gate" className="text-link hover:text-link-hover text-sm">
              How the check works
            </Link>
          </div>
          <ul className="mt-3 flex flex-col">
            {CHECKS.map((check) => (
              <Check key={check} mark={passed ? 'pass' : 'none'} note={passed ? 'Passed' : ''}>
                {check}
              </Check>
            ))}
            <Check
              mark={listed ? 'pass' : onPaper ? 'wait' : 'none'}
              note={listed ? 'Passed' : onPaper ? card.statusLabel : ''}
            >
              14 days on paper match the backtest
            </Check>
          </ul>
          {passed ? null : (
            <p className="text-amber mt-3 text-sm">
              {card.gateStatus === 'did_not_pass'
                ? 'It did not pass. The lines above say which checks failed.'
                : 'The check has not been run on this version yet.'}
            </p>
          )}
        </section>
      </article>

      <aside className="flex flex-col gap-4 lg:sticky lg:top-24">
        <section id="strategy-switch-on" className={`${CARD} shadow-lift`}>
          {card.canSwitchOn ? (
            <>
              <Label>Run it on paper</Label>
              <h2 className="mt-1.5 text-lg font-bold">Switch on, inside your limits</h2>
              <p className="text-fg-2 mt-1.5 text-sm">
                You set a budget, what each trade can lose and a daily loss limit for all its
                trades. It asks you before each trade, or places them for you: you choose.
              </p>
              <div className="mt-4">
                {switchOn === undefined ? (
                  <Link
                    href={`/strategies/${card.slug}/switch-on`}
                    className="rounded-control bg-accent hover:bg-accent-deep inline-flex min-h-12 w-full items-center justify-center px-5 text-base font-semibold text-white"
                  >
                    Switch on
                  </Link>
                ) : (
                  <SwitchOnSheet defaults={switchOn} strategyName={card.name} />
                )}
              </div>
              <p className="text-fg-3 mt-2.5 text-center text-xs">
                Paper only · nothing starts until you slide
              </p>
            </>
          ) : (
            <>
              <Label>Can’t be switched on</Label>
              <Callout tone="warning" className="mt-3">
                {card.switchOnReason ?? 'This strategy cannot be switched on.'}
              </Callout>
              <Link
                href="/rules"
                className="rounded-control border-line-strong hover:bg-hover mt-4 inline-flex min-h-11 w-full items-center justify-center border px-4 text-sm font-semibold"
              >
                Try the idea as your own rule
              </Link>
              <p className="text-fg-3 mt-2 text-xs">
                Your own rule gets the same checks before it runs.
              </p>
            </>
          )}
        </section>
        <section className="rounded-card border-line bg-raised border p-5">
          <Label>If we retire it</Label>
          <p className="text-fg-2 mt-1.5 text-[13px]">
            No new switch-ons. Running copies stop taking new entries. Any open trade keeps its stop
            until it closes.
          </p>
        </section>
      </aside>
    </div>
  );
}

const MARKS = {
  pass: { glyph: '✓', tone: 'bg-protected-bg text-up' },
  wait: { glyph: '…', tone: 'bg-warn-bg text-amber' },
  none: { glyph: '–', tone: 'bg-paper-2 text-fg-3' },
} as const;

function Check({
  mark,
  note,
  children,
}: {
  mark: keyof typeof MARKS;
  note: string;
  children: ReactNode;
}) {
  return (
    <li className="border-line grid grid-cols-[28px_minmax(0,1fr)_auto] items-center gap-2.5 border-b py-2.5 text-sm last:border-b-0">
      <span
        aria-hidden="true"
        className={`flex size-6 items-center justify-center rounded-full text-xs font-bold ${MARKS[mark].tone}`}
      >
        {MARKS[mark].glyph}
      </span>
      <span>{children}</span>
      <span className="text-fg-3 text-xs">{note}</span>
    </li>
  );
}
