'use client';

import Link from 'next/link';
import { useMemo, useState } from 'react';

import { WorstBeforeBest } from './worst-before-best';
import { AssetBadge } from '../asset-badge';
import { Badge, Segmented } from '../agent/bits';
import type { StrategyRow } from '../../lib/wire/marketplace';

/**
 * S17's switchable strategies, with the design's two orders.
 *
 * "How sturdy it is" is **the server's order** — robustness, then the smaller
 * deepest fall, then name — drawn as it arrived. "Smallest deepest fall" puts
 * the smaller fall first and keeps the server's order for ties. **Return is
 * never a sort**, and there is no rank, "best" or "recommended" anywhere.
 *
 * Comparing two paise strings is ordering, not arithmetic: BigInt compares the
 * server's integers as they are, so nothing here is rounded or converted.
 */

type Order = 'sturdy' | 'fall';

const ORDERS = [
  { id: 'sturdy', label: 'How sturdy it is' },
  { id: 'fall', label: 'Smallest deepest fall' },
] as const;

function smaller(a: string, b: string): number {
  // Falls arrive as losses; the one nearer zero is the smaller fall.
  const x = BigInt(a.replace('-', ''));
  const y = BigInt(b.replace('-', ''));
  return x < y ? -1 : x > y ? 1 : 0;
}

export function SortedStrategies({
  rows,
  id = 'strategy-sort',
}: {
  rows: readonly StrategyRow[];
  id?: string;
}) {
  const [order, setOrder] = useState<Order>('sturdy');
  const shown = useMemo(
    () =>
      order === 'sturdy'
        ? rows
        : rows
            .map((row, index) => ({ row, index }))
            .sort(
              (a, b) =>
                smaller(a.row.deepestFallPaise, b.row.deepestFallPaise) || a.index - b.index,
            )
            .map(({ row }) => row),
    [rows, order],
  );
  return (
    <>
      <div id={id} className="mb-3 flex flex-wrap items-center gap-2.5">
        <span className="text-fg-3 text-[13px]">Sorted by</span>
        <Segmented label="Sort strategies" value={order} options={ORDERS} onChange={setOrder} />
      </div>
      <ul aria-label="Strategies" className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
        {shown.map((s) => (
          <li key={s.slug}>
            <StrategyTile strategy={s} />
          </li>
        ))}
      </ul>
    </>
  );
}

/**
 * One strategy, worst first: worst month and deepest fall in the risk band,
 * then the return after fees and funding beneath them.
 *
 * Left out, because the list does not send it: the design's sparkline (the
 * curve is on the strategy's own page) and the strategy's kind.
 */
export function StrategyTile({
  strategy: s,
  desk = false,
}: {
  strategy: StrategyRow;
  desk?: boolean;
}) {
  const badge =
    s.status === 'Listed' ? (
      <Badge tone="safe">
        Listed · v<span className="num">{s.version}</span>
      </Badge>
    ) : s.status === 'Paper' ? (
      <Badge tone="warn">{s.statusLabel}</Badge>
    ) : s.status === 'Watch' ? (
      <Badge tone="warn">{s.statusLabel}</Badge>
    ) : (
      <Badge tone="risk">{s.statusLabel}</Badge>
    );
  return (
    <Link
      href={`/strategies/${s.slug}`}
      className={`rounded-card border-line hover:shadow-lift flex h-full flex-col gap-3 border p-5 transition hover:-translate-y-0.5 ${
        desk ? 'bg-[#fcfbf8]' : 'bg-raised shadow-card'
      }`}
    >
      <div className="flex items-center gap-3">
        <AssetBadge instrument={s.instrument} />
        <div className="min-w-0 flex-1">
          <h3 className="text-[17px] font-bold leading-tight tracking-[-0.01em]">{s.name}</h3>
          <p className="text-fg-3 text-xs">{s.instrument}</p>
        </div>
      </div>
      <div className="flex flex-wrap gap-1.5">{badge}</div>
      <WorstBeforeBest
        layout="tile"
        worstMonthPaise={s.worstMonthPaise}
        deepestFallPaise={s.deepestFallPaise}
        returnPaise={s.returnPaise}
      />
      {s.blockedReason === undefined ? null : (
        <p className="rounded-section bg-paper-2 text-fg-2 px-3.5 py-3 text-[13px]">
          {s.blockedReason}
        </p>
      )}
      {s.backtestedOnly === true ? (
        <p className="text-amber text-[13px] font-semibold">
          Backtested only. Not yet quality-checked.
        </p>
      ) : null}
      <p className="text-fg-2 text-[13px]">{s.robustnessLine}</p>
      <div className="border-line text-fg-3 mt-auto flex items-center justify-between gap-2 border-t pt-2.5 text-xs">
        <span>
          <span className="num">{s.trades}</span> trades
        </span>
        <span className="text-go text-[13px] font-semibold">
          {desk ? 'See why →' : 'Read it →'}
        </span>
      </div>
    </Link>
  );
}
