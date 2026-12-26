'use client';

import { useMemo, useRef, useState, type KeyboardEvent, type MouseEvent } from 'react';

import type { NewsRow } from '@/lib/api/decode/news';
import type { CandleWire } from '@/lib/contracts';
import { headlinesNear, istClock, pctChange } from '@/lib/news-view';

/**
 * "What happened around this move": the last 24 hours of 5-minute closes, with
 * a dot at each stored headline's time. A tap (or the arrow keys) puts a
 * cursor on the line and lists the headlines within an hour either side.
 *
 * A picture, not a figure to act on: the readout is the price change in
 * percent from the start of the window, and it never says why or which way.
 */

const W = 640;
const H = 210;
const PAD = { l: 8, r: 8, t: 14, b: 26 };
const DAY_S = 86_400;

interface Point {
  t: number; // ms
  v: number;
}

export function MoveChart({
  candles,
  headlines,
}: {
  candles: readonly CandleWire[];
  headlines: readonly NewsRow[];
}) {
  const svg = useRef<SVGSVGElement | null>(null);
  const [cursor, setCursor] = useState<number | null>(null);

  const points = useMemo<Point[]>(() => {
    if (candles.length === 0) return [];
    const last = candles[candles.length - 1]!.time;
    return candles
      .filter((c) => c.time >= last - DAY_S)
      .map((c) => ({ t: c.time * 1000, v: c.close }));
  }, [candles]);

  const marks = useMemo(
    () =>
      headlines
        .map((h) => ({ row: h, at: h.published.asOf ? Date.parse(h.published.asOf) : NaN }))
        .filter((h) => Number.isFinite(h.at)),
    [headlines],
  );

  if (points.length < 2) {
    return (
      <p className="text-fg-2 mt-3 text-sm">Not enough price history in the last day to draw.</p>
    );
  }

  const a = points[0]!.t;
  const b = points[points.length - 1]!.t;
  const base = points[0]!.v;
  const lo = Math.min(...points.map((p) => p.v));
  const hi = Math.max(...points.map((p) => p.v));
  const span = hi - lo || hi * 0.001 || 1;
  const x = (t: number) => PAD.l + ((t - a) / (b - a || 1)) * (W - PAD.l - PAD.r);
  const y = (v: number) => PAD.t + ((hi + span * 0.1 - v) / (span * 1.2)) * (H - PAD.t - PAD.b);
  const nearest = (t: number) =>
    points.reduce((best, p) => (Math.abs(p.t - t) < Math.abs(best.t - t) ? p : best), points[0]!);

  const line = points
    .map((p, i) => `${i ? 'L' : 'M'}${x(p.t).toFixed(1)} ${y(p.v).toFixed(1)}`)
    .join('');
  const area = `${line}L${x(b)} ${H - PAD.b}L${x(a)} ${H - PAD.b}Z`;
  const ticks: number[] = [];
  const step = 4 * 3_600_000;
  for (let t = Math.ceil(a / step) * step; t <= b; t += step) ticks.push(t);
  const visibleMarks = marks.filter((m) => m.at >= a && m.at <= b);

  function onClick(event: MouseEvent<SVGSVGElement>) {
    const target = event.target as Element;
    const at = target.getAttribute('data-at');
    if (at !== null) {
      setCursor(nearest(Number(at)).t);
      return;
    }
    const box = svg.current?.getBoundingClientRect();
    if (!box) return;
    const px = ((event.clientX - box.left) / box.width) * W;
    const t = a + ((px - PAD.l) / (W - PAD.l - PAD.r)) * (b - a);
    setCursor(nearest(Math.max(a, Math.min(b, t))).t);
  }

  function onKey(event: KeyboardEvent<SVGSVGElement>) {
    if (event.key !== 'ArrowLeft' && event.key !== 'ArrowRight') return;
    event.preventDefault();
    const i = cursor === null ? points.length - 1 : points.findIndex((p) => p.t === cursor);
    const j = Math.max(0, Math.min(points.length - 1, i + (event.key === 'ArrowLeft' ? -3 : 3)));
    setCursor(points[j]!.t);
  }

  const at = cursor === null ? null : nearest(cursor);
  const near = at === null ? [] : headlinesNear(marks, at.t);

  return (
    <>
      <div className="mt-2.5">
        <svg
          ref={svg}
          viewBox={`0 0 ${W} ${H}`}
          role="img"
          tabIndex={0}
          aria-label="Price over the last 24 hours. Use the arrow keys to move along the line."
          onClick={onClick}
          onKeyDown={onKey}
          className="focus-visible:ring-info-line block h-auto w-full cursor-crosshair rounded-[10px] outline-none focus-visible:ring-[3px]"
        >
          <defs>
            <linearGradient id="move-fill" x1="0" y1="0" x2="0" y2="1">
              <stop offset="0" stopColor="#1fbf6a" stopOpacity=".18" />
              <stop offset="1" stopColor="#1fbf6a" stopOpacity="0" />
            </linearGradient>
          </defs>
          <rect x="0" y="0" width={W} height={H} fill="var(--color-bg)" />
          <line
            x1={PAD.l}
            x2={W - PAD.r}
            y1={y(base)}
            y2={y(base)}
            stroke="var(--color-line-faint)"
            strokeDasharray="4 4"
          />
          {/* A halo in the page colour keeps the label readable where the line crosses it. */}
          <text
            x={PAD.l + 6}
            y={y(base) + 14}
            textAnchor="start"
            fontSize="10"
            fill="var(--color-fg-3)"
            stroke="var(--color-bg)"
            strokeWidth="4"
            paintOrder="stroke"
          >
            Where it was 24 hours ago
          </text>
          {ticks.map((t) => (
            <text
              key={t}
              x={x(t)}
              y={H - 8}
              textAnchor="middle"
              fontSize="11"
              fill="var(--color-fg-3)"
            >
              {istClock(new Date(t))}
            </text>
          ))}
          <path d={area} fill="url(#move-fill)" />
          <path
            d={line}
            fill="none"
            stroke="var(--color-fg)"
            strokeWidth="2"
            strokeLinejoin="round"
          />
          {at === null ? null : (
            <>
              <line
                x1={x(at.t)}
                x2={x(at.t)}
                y1={PAD.t - 6}
                y2={H - PAD.b}
                stroke="var(--color-fg)"
                strokeWidth="1.5"
                strokeDasharray="3 3"
              />
              <circle cx={x(at.t)} cy={y(at.v)} r="5" fill="var(--color-fg)" />
            </>
          )}
          {visibleMarks.map((m) => (
            <circle
              key={m.row.ref}
              data-at={m.at}
              cx={x(m.at)}
              cy={y(nearest(m.at).v)}
              r="6"
              fill="#fff"
              stroke="var(--color-kisa)"
              strokeWidth="3"
              className="cursor-pointer"
            >
              <title>{m.row.title}</title>
            </circle>
          ))}
        </svg>
      </div>
      <div className="bg-bg rounded-kisa mt-3 px-3.5 py-3 text-sm" aria-live="polite">
        {at === null ? (
          <span className="text-fg-2">
            Tap the line. I will show what was in the news within an hour either side.
          </span>
        ) : (
          <>
            <b>{istClock(new Date(at.t))} IST</b>
            {(() => {
              const pct = pctChange(base, at.v);
              return pct === null ? null : (
                <span className={pct.startsWith('-') ? 'text-down' : 'text-up'}>
                  {' '}
                  · {pct} since 24 hours ago
                </span>
              );
            })()}
            <div className="mt-2 flex flex-col gap-2">
              {near.length === 0 ? (
                <div className="text-fg-2">
                  Nothing in the news within an hour of this. Prices sometimes move with no
                  headline.
                </div>
              ) : (
                near.map((m) => (
                  <div key={m.row.ref} className="border-kisa border-l-[3px] pl-2.5">
                    <a
                      href={m.row.url}
                      target="_blank"
                      rel="noopener noreferrer nofollow"
                      className="hover:text-go font-semibold"
                    >
                      {m.row.title}
                    </a>
                    <div className="text-fg-3 text-xs">
                      {m.row.domain} via GDELT · {istClock(new Date(m.at))} IST
                    </div>
                  </div>
                ))
              )}
            </div>
          </>
        )}
      </div>
    </>
  );
}
