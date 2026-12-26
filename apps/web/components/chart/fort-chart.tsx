'use client';

import { useCallback, useEffect, useRef, useState, type PointerEvent, type ReactNode } from 'react';

import { formatRupees } from '@fortitude/ui';

import type {
  CandleWire,
  ChartMarker,
  IndicatorKey,
  OrderLine,
  RupeeTick,
  Side,
} from '@/lib/contracts';
import type { ChartEngine } from '@/lib/chart/engine';
import { lightweightChartEngine } from '@/lib/chart/lightweight-engine';
import { snapped, tickDecimals, type Lines } from '@/lib/chart/geometry';

/**
 * `<FortChart>` — the one chart component (T13).
 *
 * The candles come from whichever `ChartEngine` is configured; everything a
 * trade needs is drawn by us on an overlay above it:
 *
 * - **three order lines** he drags, each carrying its own rupee figure, which
 *   the server sent and this component only renders;
 * - **his own entries and exits**, as the engine's markers;
 * - **the next scheduled event** as a vertical marker, pinned at the right edge
 *   when it falls past the last candle, which it usually does.
 *
 * Why an overlay rather than a plugin: a library's price line cannot carry a
 * rupee figure or obey the stop rules, and spec 04's chart-stack section plans
 * for "dragging added by us" either way.
 *
 * Dragging works with a pointer, with touch (the handle is a 44px control and
 * sets `touch-action: none`), and from the keyboard: the handle is a real
 * button, and the arrow keys move the line a tick at a time.
 *
 * The chart's coordinates live in state rather than being read off the engine
 * while rendering, so the overlay re-draws when the chart does and only then.
 */

export interface OrderLinesModel {
  side: Side;
  lines: Lines;
  /** The rupee figure beside each line, as the server's reply rendered. */
  labels: Record<OrderLine, ReactNode>;
  /** Off while the market is shut, the feed is stale, or a line is blocked. */
  draggable: boolean;
  /** The line that is currently refused, drawn red. */
  blocked?: OrderLine;
}

export interface FortChartProps {
  symbol: string;
  candles: CandleWire[];
  markers: ChartMarker[];
  indicators: Partial<Record<IndicatorKey, (number | null)[]>>;
  tickSize: string;
  priceDecimals: number;
  orderLines?: OrderLinesModel;
  /** Fires on every pointer move, with the price under the handle. */
  onDrag?: (line: OrderLine, price: number) => void;
  /** Fires once the drag stops, which is when the card is re-priced. */
  onDragEnd?: (line: OrderLine) => void;
  /** Horizontal lines he has drawn, as prices. */
  drawings?: number[];
  /** A tap on the plot while the line tool is armed. */
  onPlaceDrawing?: (price: number) => void;
  height?: number;
  /**
   * Draw the library's own dollar scale instead of the rupee one. Off by
   * default: rupees first (rule 1), with the dollar scale one tap behind.
   */
  showDollarAxis?: boolean;
  /**
   * Round-rupee labels for the price scale, each at the dollar price the server
   * placed it at (the same conversion the ticket uses). The chart draws them
   * where they were put and converts nothing. Without them the scale can only
   * be drawn in dollars.
   */
  rupeeTicks?: RupeeTick[];
  /**
   * The newest bar with the live price folded in (`foldLivePrice`). Drawn over
   * the stored bars without refitting the view, so his zoom stays put.
   */
  liveBar?: CandleWire | null;
  /** The live price's tag at the right edge, as the server's rupees rendered. */
  lastPrice?: { price: number; label: ReactNode };
  /** The normal daily wiggle around the live price, as two prices. */
  band?: { low: number; high: number };
}

/** A snapshot of where prices and times sit, taken whenever the chart redraws. */
interface Projection {
  priceToY: (price: number) => number | null;
  timeToX: (time: number) => number | null;
  rightOffset: number;
  width: number;
  /** The prices at the top and the bottom of the plot. */
  priceTop: number | null;
  priceBottom: number | null;
  height: number;
}

const ALL_KEYS: readonly IndicatorKey[] = [
  'sma20',
  'ema20',
  'rsi14',
  'macd',
  'macd_signal',
  'macd_hist',
  'bb_upper',
  'bb_middle',
  'bb_lower',
  'vwap',
];

const LINE_STYLES: Record<OrderLine, string> = {
  entry: 'border-link',
  stop: 'border-down',
  target: 'border-up',
};

const HANDLE_STYLES: Record<OrderLine, string> = {
  entry: 'bg-link',
  stop: 'bg-down',
  target: 'bg-up',
};

const LINE_LABELS: Record<OrderLine, string> = {
  entry: 'Entry',
  stop: 'Stop',
  target: 'Target',
};

export function FortChart({
  symbol,
  candles,
  markers,
  indicators,
  tickSize,
  priceDecimals,
  orderLines,
  onDrag,
  onDragEnd,
  drawings = [],
  onPlaceDrawing,
  height = 420,
  showDollarAxis = false,
  rupeeTicks,
  lastPrice,
  liveBar = null,
  band,
}: FortChartProps) {
  const host = useRef<HTMLDivElement>(null);
  const engine = useRef<ChartEngine | null>(null);
  const dragging = useRef<OrderLine | null>(null);
  const [projection, setProjection] = useState<Projection | null>(null);

  // Read off the engine here, in a callback the engine calls after it draws.
  // Never during render: the overlay renders from `projection`.
  const project = useCallback(() => {
    const current = engine.current;
    const container = host.current;
    if (current === null || container === null) return;
    setProjection({
      priceToY: (price) => current.priceToY(price),
      timeToX: (time) => current.timeToX(time),
      rightOffset: current.rightOffset(),
      width: container.clientWidth,
      priceTop: current.yToPrice(0),
      priceBottom: current.yToPrice(container.clientHeight),
      height: container.clientHeight,
    });
  }, []);

  useEffect(() => {
    const container = host.current;
    if (container === null) return;
    const created = lightweightChartEngine.create(container, {
      attribution: true,
      priceDecimals,
      minMove: Number(tickSize),
    });
    created.onRedraw(project);
    engine.current = created;
    return () => {
      created.destroy();
      engine.current = null;
    };
    // Rebuilt only when the instrument's price format changes.
  }, [symbol, tickSize, priceDecimals, project]);

  useEffect(() => {
    engine.current?.setCandles(candles);
  }, [candles]);

  useEffect(() => {
    if (liveBar !== null) engine.current?.updateBar(liveBar);
  }, [liveBar, candles]);

  useEffect(() => {
    engine.current?.setMarkers(markers);
  }, [markers]);

  // The scale is always there: round rupees a unit when the server placed
  // them, dollars when he asks for them or when there are none.
  const rupeeScale = !showDollarAxis && rupeeTicks !== undefined && rupeeTicks.length > 0;
  useEffect(() => {
    engine.current?.setPriceScale(rupeeScale ? 'rupees' : 'dollars');
  }, [rupeeScale, symbol, tickSize, priceDecimals]);

  useEffect(() => {
    const current = engine.current;
    if (current === null) return;
    for (const key of ALL_KEYS) current.setIndicator(key, indicators[key] ?? null);
  }, [indicators]);

  // Keep all three lines in view. A stop one day's typical move away is far
  // outside a 1-minute chart's own range, and a line he cannot see is worse
  // than no line at all.
  const anchorKey =
    orderLines === undefined
      ? null
      : `${orderLines.lines.entry}:${orderLines.lines.stop}:${orderLines.lines.target}`;
  useEffect(() => {
    if (anchorKey === null) {
      engine.current?.setPriceAnchors(null);
      return;
    }
    engine.current?.setPriceAnchors(anchorKey.split(':').map(Number));
  }, [anchorKey, candles]);

  const priceAt = (clientY: number): number | null => {
    const container = host.current;
    const current = engine.current;
    if (container === null || current === null) return null;
    const box = container.getBoundingClientRect();
    const value = current.yToPrice(clientY - box.top);
    return value === null ? null : snapped(value, tickSize);
  };

  const startDrag = (line: OrderLine) => (event: PointerEvent<HTMLButtonElement>) => {
    if (orderLines?.draggable !== true) return;
    dragging.current = line;
    event.currentTarget.setPointerCapture(event.pointerId);
  };
  const moveDrag = (event: PointerEvent<HTMLButtonElement>) => {
    const line = dragging.current;
    if (line === null) return;
    const price = priceAt(event.clientY);
    if (price !== null) onDrag?.(line, price);
  };
  const endDrag = () => {
    const line = dragging.current;
    dragging.current = null;
    if (line !== null) onDragEnd?.(line);
  };

  const nudgeByTick = (line: OrderLine, steps: number) => {
    if (orderLines === undefined) return;
    const size = Number(tickSize) || 0;
    const to = Number((orderLines.lines[line] + steps * size).toFixed(tickDecimals(tickSize)));
    onDrag?.(line, to);
    onDragEnd?.(line);
  };

  const rightOffset = projection?.rightOffset ?? 56;
  const event = markers.find((m) => m.kind === 'event');
  const eventX = event === undefined ? null : (projection?.timeToX(event.time) ?? null);
  const eventLeft =
    projection === null
      ? undefined
      : eventX === null
        ? Math.max(0, projection.width - rightOffset - 10)
        : Math.min(eventX, Math.max(0, projection.width - rightOffset - 10));

  return (
    <div className="relative w-full" style={{ height }}>
      <div
        ref={host}
        className="absolute inset-0"
        onClick={(e) => {
          if (onPlaceDrawing === undefined) return;
          const price = priceAt(e.clientY);
          if (price !== null) onPlaceDrawing(price);
        }}
      />

      {/* The next scheduled event (T6). Pinned at the right edge when it falls
          past the last candle, which it does on every short timeframe. */}
      {event === undefined || eventLeft === undefined ? null : (
        <div
          aria-hidden="true"
          className="pointer-events-none absolute inset-y-0 z-10"
          style={{ left: eventLeft }}
        >
          <div className="border-amber h-full border-l border-dashed" />
          <span className="bg-high text-amber absolute left-1 top-2 max-w-[150px] rounded px-1.5 py-0.5 text-[11px] leading-tight">
            {event.text}
            {event.at === undefined ? '' : ` · ${event.at}`}
          </span>
        </div>
      )}

      {/* Lines he has drawn. Each one can carry an alert or start a rule. */}
      {drawings.map((price) => {
        const top = projection?.priceToY(price) ?? null;
        if (top === null) return null;
        return (
          <div
            key={`drawing-${price}`}
            aria-hidden="true"
            className="pointer-events-none absolute left-0 z-10"
            style={{ top, right: rightOffset }}
          >
            <div className="border-fg-3 border-t border-dashed" />
          </div>
        );
      })}

      {/* The normal daily wiggle, a shaded band either side of the price. */}
      {band === undefined
        ? null
        : (() => {
            const top = projection?.priceToY(band.high) ?? null;
            const bottom = projection?.priceToY(band.low) ?? null;
            if (top === null || bottom === null) return null;
            return (
              <div
                aria-hidden="true"
                data-testid="daily-wiggle"
                className="bg-info-bg border-link/30 pointer-events-none absolute left-0 z-0 border-y border-dashed opacity-60"
                style={{ top, height: Math.max(0, bottom - top), right: rightOffset }}
              />
            );
          })()}

      {/* The rupee scale: round rupee labels and faint lines at the prices the
          server placed them. More of them show as he zooms in. */}
      {rupeeScale && projection !== null
        ? visibleTicks(rupeeTicks, projection).map((tick) => {
            const top = projection.priceToY(Number(tick.price));
            if (top === null || top < 8 || top > projection.height - 8) return null;
            return (
              <div
                key={tick.paise}
                aria-hidden="true"
                data-testid="rupee-tick"
                className="pointer-events-none absolute left-0 z-0 flex items-center"
                style={{ top, right: 0 }}
              >
                <div className="border-line min-w-0 flex-1 border-t" />
                <span
                  className="text-fg-2 num shrink-0 -translate-y-px pr-1.5 text-right text-[11px] leading-none"
                  style={{ width: rightOffset }}
                >
                  {formatRupees(tick.paise, { whole: true })}
                </span>
              </div>
            );
          })
        : null}

      {/* The live price in rupees, where the dollar scale's own tag would be. */}
      {lastPrice === undefined
        ? null
        : (() => {
            const top = projection?.priceToY(lastPrice.price) ?? null;
            if (top === null) return null;
            return (
              <div
                aria-hidden="true"
                className="pointer-events-none absolute left-0 z-10 flex items-center"
                style={{ top: top - 11, right: rightOffset }}
              >
                <div className="border-fg-3 min-w-0 flex-1 border-t border-dotted opacity-50" />
                <span
                  data-testid="last-price-rupees"
                  className="bg-fg text-bg num shrink-0 rounded px-1.5 py-0.5 text-[11px] font-semibold leading-tight"
                >
                  {lastPrice.label}
                </span>
              </div>
            );
          })()}

      {/* The three order lines. */}
      {orderLines === undefined
        ? null
        : (['target', 'entry', 'stop'] as OrderLine[]).map((line) => {
            const price = orderLines.lines[line];
            const top = projection?.priceToY(price) ?? null;
            if (top === null) return null;
            const blocked = orderLines.blocked === line;
            return (
              <div
                key={line}
                // Above the chart. Its canvas is transparent, so without this
                // the handles are visible through it and still not clickable:
                // the canvas wins the hit test and the drag never starts.
                className="absolute left-0 z-20 flex items-center gap-2"
                style={{ top: top - 22, right: rightOffset + 4, height: 44 }}
              >
                <div
                  aria-hidden="true"
                  className={`${blocked ? 'border-down' : LINE_STYLES[line]} min-w-0 flex-1 border-t border-dashed`}
                />
                <span
                  className={`${
                    blocked ? 'border-down text-down' : 'border-line-faint text-fg'
                  } bg-raised num shrink-0 rounded border px-1.5 py-0.5 text-[11px] leading-tight`}
                >
                  {orderLines.labels[line]}
                </span>
                <button
                  type="button"
                  disabled={!orderLines.draggable}
                  aria-label={`${LINE_LABELS[line]} at ${price.toFixed(priceDecimals)}. Drag it, or use the arrow keys to move it a tick at a time.`}
                  onPointerDown={startDrag(line)}
                  onPointerMove={moveDrag}
                  onPointerUp={endDrag}
                  onPointerCancel={endDrag}
                  onKeyDown={(e) => {
                    if (e.key === 'ArrowUp') nudgeByTick(line, 1);
                    else if (e.key === 'ArrowDown') nudgeByTick(line, -1);
                    else if (e.key === 'PageUp') nudgeByTick(line, 10);
                    else if (e.key === 'PageDown') nudgeByTick(line, -10);
                    else return;
                    e.preventDefault();
                  }}
                  className={`${blocked ? 'bg-down' : HANDLE_STYLES[line]} text-bg rounded-control flex h-11 w-11 shrink-0 touch-none items-center justify-center text-[10px] font-bold disabled:opacity-40`}
                >
                  {LINE_LABELS[line].slice(0, 1)}
                </button>
              </div>
            );
          })}
    </div>
  );
}

/**
 * The ticks to draw: as many levels of detail as fit without crowding, at about
 * one a 44px of height. Counting what is in view, not working anything out.
 */
function visibleTicks(ticks: RupeeTick[] | undefined, view: Projection): RupeeTick[] {
  if (ticks === undefined || view.priceTop === null || view.priceBottom === null) return [];
  const high = Math.max(view.priceTop, view.priceBottom);
  const low = Math.min(view.priceTop, view.priceBottom);
  const inView = ticks.filter((t) => Number(t.price) >= low && Number(t.price) <= high);
  const room = Math.max(3, Math.floor(view.height / 44));
  let chosen = 0;
  for (const level of [5, 4, 3, 2, 1, 0]) {
    if (inView.filter((t) => t.level === level).length <= room) {
      chosen = level;
      break;
    }
  }
  return inView.filter((t) => t.level === chosen);
}
