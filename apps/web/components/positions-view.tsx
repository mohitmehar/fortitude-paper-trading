'use client';

import { useState } from 'react';

import { MoneyText, Pill } from '@fortitude/ui';

import { PositionCard } from '@/components/position-card';
import { closedTrades, orders, positions } from '@/lib/fixtures';

type Tab = 'open' | 'closed';

/** S25: open positions and orders, and a Closed tab for the last 30 days. */
export function PositionsView() {
  const [tab, setTab] = useState<Tab>('open');

  return (
    <>
      <div className="mb-4">
        <Pill tone="neutral">Paper · nothing here is real money</Pill>
      </div>
      <div role="tablist" aria-label="Positions" className="mb-4 flex gap-2">
        {(['open', 'closed'] as const).map((t) => (
          <button
            key={t}
            role="tab"
            type="button"
            id={`tab-${t}`}
            aria-selected={tab === t}
            aria-controls={`panel-${t}`}
            onClick={() => setTab(t)}
            className={`rounded-control min-h-11 border px-4 text-sm ${
              tab === t
                ? 'border-link bg-info-bg text-fg'
                : 'border-line-strong text-fg-2 hover:text-fg'
            }`}
          >
            {t === 'open' ? 'Open' : 'Closed'}
          </button>
        ))}
      </div>

      {tab === 'open' ? (
        <div role="tabpanel" id="panel-open" aria-labelledby="tab-open">
          <div className="grid gap-3 md:grid-cols-2">
            {positions.map((p) => (
              <PositionCard key={p.id} position={p} withActions />
            ))}
          </div>

          <h2 className="mb-3 mt-8 text-base font-semibold">Open orders</h2>
          <ul className="divide-line rounded-card border-line-strong bg-raised divide-y border">
            {orders.map((o) => (
              <li
                key={o.id}
                className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1 px-4 py-3"
              >
                <span className="num text-sm">{o.id}</span>
                <span className="text-fg-2 text-[13px]">
                  {o.instrument}: {o.summary}
                </span>
                <span className="text-fg-3 text-[13px]">
                  {o.state} · <span className="num">{o.placedAt}</span>
                </span>
              </li>
            ))}
          </ul>
        </div>
      ) : (
        <div role="tabpanel" id="panel-closed" aria-labelledby="tab-closed">
          <p className="text-fg-2 mb-3 text-[13px]">The last 30 days.</p>
          <ul className="divide-line rounded-card border-line-strong bg-raised divide-y border">
            {closedTrades.map((c) => (
              <li
                key={c.id}
                className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1 px-4 py-3"
              >
                <span className="text-sm font-medium">
                  {c.instrument}, {c.direction}
                </span>
                <MoneyText
                  paise={c.resultPaise}
                  whole
                  signed
                  tone={c.resultPaise < 0n ? 'down' : 'up'}
                />
                <span className="text-fg-2 text-[13px]">{c.reason}</span>
                <span className="num text-fg-3 text-xs">
                  {c.id} · {c.closedAt}
                </span>
              </li>
            ))}
          </ul>
        </div>
      )}
    </>
  );
}
