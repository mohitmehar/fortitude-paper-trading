'use client';

import Link from 'next/link';
import { useEffect, useId, useMemo, useRef, useState, type CSSProperties } from 'react';

import { Callout, MoneyText, Pill } from '@fortitude/ui';

import { FortChart, type OrderLinesModel } from '@/components/chart/fort-chart';
import { AssetBadge } from '@/components/asset-badge';
import { EventNote, WhatsHappening } from '@/components/chart/chart-kisa';
import { MarketContextStrip, useMarketContext } from '@/components/chart/market-context-strip';
import { ShowMeAround, useFirstVisitTour, type KisaTourStep } from '@/components/kisa';
import {
  SizedResult,
  SizingControls,
  StopAndTarget,
  useSizedTrade,
} from '@/components/trade/option-a';
import { fetchCandles, fetchIndicators } from '@/lib/api/browser';
import { alignToCandles } from '@/lib/chart/align';
import { INDICATOR_LAYERS } from '@/lib/chart/engine';
import { BAR_SECONDS, foldLivePrice } from '@/lib/chart/live-bar';
import { useLivePrice } from '@/lib/chart/use-live-price';
import { phoneChartHeight } from '@/lib/chart/phone-height';
import { dragLine, tickDecimals, type Lines } from '@/lib/chart/geometry';
import type {
  CandleWire,
  CandlesResponse,
  IndicatorsResponse,
  OrderLine,
  Resolution,
  Side,
} from '@/lib/contracts';
import { marketState } from '@/lib/market-state';
import { formatBps } from '@/lib/format';
import { chartReviewHref } from '@/lib/review-href';
import { useFixedTabBarHeight } from '@/lib/use-tab-bar-height';
import { DEFAULT_RESOLUTION, RESOLUTIONS, type InstrumentSpec } from '@/lib/instruments';

/**
 * Chart trading (T3, T6, T13) — S12, on the Kisa design (`chart.html`).
 *
 * The loop, and where each number comes from:
 *
 * 1. Buy or Sell draws the entry at the live price, as a limit.
 * 2. The order panel is Option A (`components/trade/option-a.tsx`, the same
 *    as Simple trade): his stop from sign-up, and leverage or capital on one
 *    slider. The engine places the stop and target from those
 *    (`POST /api/v1/cards/sized`) and the chart draws them where it put them.
 *    **The browser never works a rupee out.**
 * 3. Dragging the entry moves all three lines together (`dragLine`, price
 *    geometry only) and asks again; the stop and target follow his size, so
 *    they are moved with leverage, capital or the target pills, not by hand.
 * 4. Review hands the draft to the trade card, which runs the same engine again
 *    and carries the slide. The side card here places nothing.
 *
 * Left out on purpose, because nothing serves them yet: indicators (the
 * indicator route answers from fixtures only), trend, ray and zone drawings,
 * the "normal daily wiggle" band, and the design's sample habit nudges. Level
 * lines are drawn and kept on this page only.
 *
 * On a phone the side card is a bottom sheet above the tab bar. It opens
 * collapsed so the chart is visible: a handle with Buy and Sell before a side
 * is picked, then a one-line summary (lose, make) that opens to the whole card.
 *
 * Rupees first (rule 1): the price scale is the chart library's and is in
 * dollars, so it is hidden by default and one tap behind; the live price's tag
 * is the api's rupees a unit (`markPaise`), and each order line's pill carries
 * the engine's rupee figure. Nothing is converted in the browser.
 */

type LayerId = (typeof INDICATOR_LAYERS)[number]['id'];
/** RSI and MACD share the pane under the candles and not a scale: one at a time. */
const LOWER_PANE: readonly LayerId[] = ['rsi', 'macd'];

/** "1D" rather than "Daily" in the design's segmented control. */
const SHORT: Record<Resolution, string> = {
  '1m': '1m',
  '5m': '5m',
  '15m': '15m',
  '1h': '1h',
  '4h': '4h',
  '1d': '1D',
};

const CHART_TOUR: readonly KisaTourStep[] = [
  {
    el: '[data-kisa="chart-side"]',
    text: 'Pick Buy or Sell and I draw your entry, stop and target from today’s normal move.',
  },
  {
    el: 'section[aria-label="Price chart"]',
    text: 'Drag the entry to set your price. The stop and target follow your size, worked out by the engine.',
  },
  {
    el: '[data-kisa="chart-side"]',
    text: 'Most you can lose on this trade comes first. Review opens the full card, where you slide to place it.',
    yes: 'Done',
  },
];

export interface ChartTradingProps {
  spec: InstrumentSpec;
}

/** Older than this, a polled price is not drawn into the newest bar (rule 11's 30 s). */
const STALE_PRICE_DRAW_MS = 30_000;

export function ChartTrading({ spec }: ChartTradingProps) {
  const [resolution, setResolution] = useState<Resolution>(DEFAULT_RESOLUTION);
  const [feedData, setFeedData] = useState<CandlesResponse | null>(null);
  const [side, setSide] = useState<Side | null>(null);
  // His entry, in dollars a unit (a limit); null until a side is picked.
  const [entryPrice, setEntryPrice] = useState<number | null>(null);
  // Where an entry drag has put the three lines, until the engine answers.
  const [dragged, setDragged] = useState<Lines | null>(null);
  const [note, setNote] = useState<string | undefined>(undefined);
  const [drawings, setDrawings] = useState<number[]>([]);
  const [armed, setArmed] = useState(false);
  const [failed, setFailed] = useState<string | null>(null);
  const [sheetChoice, setSheetOpen] = useState(false);
  // On a phone the sheet opens collapsed, so the chart is the first thing he
  // sees; before a side is picked its handle carries Buy and Sell.
  const sheetOpen = sheetChoice;
  const [dollarAxis, setDollarAxis] = useState(false);
  const context = useMarketContext(spec.id);
  const sheetId = useId();
  const tabBar = useFixedTabBarHeight();
  // On a phone the chart is only as tall as leaves it clear of the collapsed
  // trade sheet, so its stop line and pill are never under the sheet.
  const chartBox = useRef<HTMLDivElement>(null);
  const [phoneHeight, setPhoneHeight] = useState<number | undefined>(undefined);

  useFirstVisitTour('trade-chart', CHART_TOUR);

  // Indicators (D7): values come from the server, never worked out here. The
  // route answers from fixtures only today, so the control appears only once
  // the server has actually served a series for this instrument and timeframe.
  const [layers, setLayers] = useState<readonly LayerId[]>([]);
  const [indicatorsOpen, setIndicatorsOpen] = useState(false);
  const [indicators, setIndicators] = useState<IndicatorsResponse | null>(null);
  const [indicatorsServed, setIndicatorsServed] = useState(false);
  const wanted = useMemo(
    () => INDICATOR_LAYERS.filter((l) => layers.includes(l.id)).flatMap((l) => [...l.keys]),
    [layers],
  );
  useEffect(() => {
    let live = true;
    fetchIndicators(spec.id, resolution, wanted.length === 0 ? ['sma20'] : wanted)
      .then((data) => {
        if (!live) return;
        setIndicatorsServed(Object.keys(data.series).length > 0);
        setIndicators(data);
      })
      .catch(() => {
        if (live) setIndicatorsServed(false);
      });
    return () => {
      live = false;
    };
  }, [spec.id, resolution, wanted]);

  // Candles. Fetched per instrument and timeframe, not polled: re-sending the
  // whole series would fight his own zoom. The live stream replaces this.
  useEffect(() => {
    let live = true;
    fetchCandles(spec.id, resolution)
      .then((data) => {
        if (live) setFeedData(data);
      })
      .catch(() => {
        if (live) setFailed('Prices could not be loaded.');
      });
    return () => {
      live = false;
    };
  }, [spec.id, resolution]);

  /**
   * Only the series for the instrument and timeframe on screen. Derived rather
   * than cleared in an effect, so a switch never shows another instrument's
   * candles for a frame.
   */
  const loaded =
    feedData !== null && feedData.symbol === spec.id && feedData.resolution === resolution
      ? feedData
      : null;

  // The live price, polled while the tab is visible. The stored bars are a
  // backfill, so the right edge and the stale-price state come from this.
  const live = useLivePrice(spec.id, loaded !== null);
  const view =
    loaded === null || live === null
      ? loaded
      : {
          ...loaded,
          markPrice: live.markPrice,
          markPaise: live.markPaise ?? loaded.markPaise,
          priceAgeMs: live.priceAgeMs,
          marketOpen: live.marketOpen,
        };
  const barsKey =
    loaded === null
      ? null
      : `${loaded.symbol}:${loaded.resolution}:${loaded.candles.length}:${loaded.candles.at(-1)?.time ?? 0}`;
  const [liveBar, setLiveBar] = useState<{ key: string; bar: CandleWire } | null>(null);
  // Folded as each new price arrives, during render (React's "adjust state when
  // a prop changes" pattern), so the bar never lags the price by a frame.
  const [foldedPrice, setFoldedPrice] = useState<typeof live>(null);
  if (live !== foldedPrice) {
    setFoldedPrice(live);
    // A stale price is not drawn as if it were the market now (rule 11).
    if (
      loaded !== null &&
      barsKey !== null &&
      live !== null &&
      live.priceAgeMs <= STALE_PRICE_DRAW_MS
    ) {
      const base =
        liveBar !== null && liveBar.key === barsKey ? liveBar.bar : loaded.candles.at(-1);
      const next = foldLivePrice(
        base,
        Number(live.markPrice),
        live.atSeconds,
        BAR_SECONDS[loaded.resolution],
      );
      if (next !== null) setLiveBar({ key: barsKey, bar: next });
    }
  }
  const shownLiveBar = liveBar !== null && liveBar.key === barsKey ? liveBar.bar : null;

  const hasChart = loaded !== null;
  useEffect(() => {
    const box = chartBox.current;
    if (tabBar === null || box === null) {
      setPhoneHeight(undefined);
      return;
    }
    const measure = () => {
      const top = box.getBoundingClientRect().top + window.scrollY;
      setPhoneHeight(
        phoneChartHeight({ viewportHeight: window.innerHeight, chartTop: top, tabBar }),
      );
    };
    measure();
    // The header above grows as the price and context arrive.
    const again = window.setTimeout(measure, 800);
    window.addEventListener('resize', measure);
    return () => {
      window.clearTimeout(again);
      window.removeEventListener('resize', measure);
    };
  }, [tabBar, hasChart]);

  // Only the instrument and timeframe on screen, laid onto these candles by
  // bar time (`times`), since a 1m bar can close between the two requests.
  const activeIndicators =
    wanted.length > 0 &&
    loaded !== null &&
    indicators !== null &&
    indicators.symbol === spec.id &&
    indicators.resolution === resolution
      ? alignToCandles(
          loaded.candles.map((c) => c.time),
          indicators.series,
          indicators.times,
        )
      : {};

  const state = marketState({
    priceAgeMs: view?.priceAgeMs ?? 0,
    marketOpen: view?.marketOpen ?? true,
    shutNote: loaded?.shutNote,
    feed: loaded?.feed,
  });

  const decimals = tickDecimals(spec.tickSize);
  // Leverage is explicit on every order (rule 2): the engine's, carried by Review.
  const trade = useSizedTrade({
    instrument: spec.id,
    side: side ?? 'buy',
    entry: entryPrice === null ? undefined : entryPrice.toFixed(decimals),
    enabled: side !== null && entryPrice !== null,
  });
  const sized = side === null ? null : trade.sized;
  const preview = sized?.preview ?? null;
  const pending = trade.pending;
  const failedSizing = trade.failed;

  // The engine's lines once it has answered; while a drag or a new question is
  // in flight, where the drag put them (or the server's starting lines, before
  // the first answer).
  const placeholder = side === null ? undefined : loaded?.defaults[side];
  const engineLines: Lines | null =
    preview === null
      ? null
      : {
          entry: Number(preview.entry),
          stop: Number(preview.stop),
          target: Number(preview.target ?? preview.stop),
        };
  // A drag is shown only until the engine has answered for the entry it set.
  const dragShown =
    dragged !== null && (engineLines === null || engineLines.entry !== dragged.entry);
  const lines: Lines | null =
    side === null || entryPrice === null
      ? null
      : dragShown
        ? dragged
        : (engineLines ??
          (placeholder === undefined
            ? null
            : {
                entry: entryPrice,
                stop: Number(placeholder.stop),
                target: Number(placeholder.target),
              }));

  const start = (nextSide: Side) => {
    const defaults = loaded?.defaults[nextSide];
    if (defaults === undefined) return;
    setSide(nextSide);
    setEntryPrice(Number(defaults.entry));
    setDragged(null);
    setNote(undefined);
  };

  const clear = () => {
    setSide(null);
    setEntryPrice(null);
    setDragged(null);
    setNote(undefined);
  };

  const onDrag = (line: OrderLine, price: number) => {
    if (side === null || lines === null) return;
    if (line !== 'entry') {
      setNote(
        'The stop and target follow your size. Change leverage, capital or the target to move them.',
      );
      return;
    }
    const moved = dragLine(
      line,
      side,
      lines,
      price,
      spec.tickSize,
      sized?.leverage ?? 1,
      spec.maintenanceMarginFraction,
    );
    setDragged(moved.lines);
    setEntryPrice(moved.lines.entry);
    setNote(undefined);
  };

  const onDragEnd = () => undefined;

  // A pill shows its line's rupee price only when the engine has priced where the
  // line now sits; while one is being dragged it says just the name.
  const settled = preview !== null && !pending;

  const orderLines: OrderLinesModel | undefined =
    side === null || lines === null
      ? undefined
      : {
          side,
          lines,
          draggable: !state.newEntriesBlocked,
          blocked: note === undefined ? undefined : 'stop',
          // "Stop ₹2,05,488 · −₹499": the line's price in rupees a unit (the same
          // conversion as the scale), then the engine's rupee figure for it.
          labels: {
            entry: (
              <Figure
                name="Entry"
                price={settled ? preview.entryPaise : undefined}
                paise={preview?.marginPaise}
                pending={pending}
                label="held"
              />
            ),
            stop: (
              <Figure
                name="Stop"
                price={settled ? preview.stopPaise : undefined}
                paise={preview?.maxLossPaise}
                pending={pending}
                sign="−"
                round="up"
              />
            ),
            target: (
              <Figure
                name="Target"
                price={
                  settled && preview.targetPaise !== undefined ? preview.targetPaise : undefined
                }
                paise={preview?.targetGainPaise}
                pending={pending}
                sign="+"
                round="down"
              />
            ),
          },
        };

  const reviewHref =
    side === null || sized === null || preview === null
      ? '#'
      : chartReviewHref({
          instrument: spec.id,
          side,
          maxLossPaise: preview.requestedMaxLossPaise,
          entry: preview.entry,
          stop: preview.stop,
          target: preview.target ?? preview.stop,
          leverage: sized.leverage,
        });
  const canReview = preview !== null && preview.allowed && !pending;
  const sideWord = side === 'sell' ? 'down' : 'up';

  return (
    <div className="flex flex-col gap-4">
      <section className="flex flex-wrap items-end justify-between gap-3">
        <div className="flex items-center gap-3.5">
          <AssetBadge instrument={spec.id} size={52} />
          <div className="min-w-0">
            <h1 className="text-[28px] font-bold leading-[1.1]">{spec.plainName}</h1>
            <p className="mt-0.5 flex flex-wrap items-baseline gap-x-3 gap-y-1">
              {loaded === null ? (
                <span className="text-fg-3 text-sm">Loading the price…</span>
              ) : (
                <PriceInRupees
                  markPaise={view?.markPaise}
                  dollars={Number(view?.markPrice ?? loaded.markPrice).toFixed(
                    tickDecimals(loaded.tickSize),
                  )}
                />
              )}
              {context === null ? null : (
                <span
                  data-testid="chart-move"
                  className={`num text-[13px] font-semibold ${context.move24hBps < 0 ? 'text-down' : 'text-up'}`}
                >
                  <span aria-hidden="true">{context.move24hBps < 0 ? '▼ ' : '▲ '}</span>
                  {context.move24hPaise === undefined ? null : (
                    <>
                      <MoneyText paise={context.move24hPaise.replace(/^-/, '')} whole /> ·{' '}
                    </>
                  )}
                  {formatBps(context.move24hBps)}
                  <span className="text-fg-3 font-normal"> in 24 hours</span>
                </span>
              )}
              {/* A paused-price note is a sentence: it wraps, or it makes the page
                  wider than a phone and pushes the chat's close button off it. */}
              <Pill
                tone={state.level === 'normal' ? 'protected' : 'warning'}
                className="whitespace-normal"
              >
                {state.level === 'normal' ? 'Live prices' : (state.note ?? 'Paused')}
              </Pill>
              <span className="text-fg-3 text-xs">Paper, not real money</span>
            </p>
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-3">
          <span className="max-[47.5rem]:hidden">
            <ShowMeAround />
          </span>
          <div
            role="group"
            aria-label="Timeframe"
            className="bg-paper-2 inline-flex max-w-full gap-0.5 overflow-x-auto rounded-full p-1"
          >
            {RESOLUTIONS.map((r) => (
              <button
                key={r.id}
                type="button"
                aria-pressed={resolution === r.id}
                aria-label={r.label}
                onClick={() => setResolution(r.id)}
                className={`num min-h-11 min-w-11 shrink-0 rounded-full px-3 text-[13px] font-semibold ${
                  resolution === r.id ? 'bg-raised text-fg shadow-soft' : 'text-fg-2 hover:text-fg'
                }`}
              >
                {SHORT[r.id]}
              </button>
            ))}
          </div>
        </div>
      </section>

      {/* On a phone the chart comes first: the strip would push it under the
          trade bar (about 100px of chart showed at 360x740), so it follows. */}
      <MarketContextStrip context={context} className="max-[47.5rem]:order-last" />

      <div className="flex flex-col gap-4 lg:grid lg:grid-cols-[minmax(0,1fr)_360px] lg:items-start">
        <div className="flex min-w-0 flex-col gap-4">
          <section
            aria-label="Price chart"
            className="rounded-card border-line-strong bg-raised shadow-card min-w-0 overflow-hidden border"
          >
            <div className="border-line max-[47.5rem]:flex-nowrap max-[47.5rem]:overflow-x-auto flex flex-wrap items-center gap-2 border-b px-3 py-2">
              <h2 className="max-[47.5rem]:hidden mr-auto text-sm font-semibold">
                {spec.plainName}
              </h2>
              {/* Rule 1: the scale is the library's, in dollars, and the browser
                may not convert it; the rupee tag and the line pills carry the
                rupees, and the dollar scale is one tap behind. Without a rupee
                price from the server the scale stays on, labelled. */}
              {loaded?.rupeeTicks === undefined ? (
                <span className="text-fg-3 text-xs">Scale in dollars</span>
              ) : (
                <button
                  type="button"
                  aria-pressed={dollarAxis}
                  onClick={() => setDollarAxis((d) => !d)}
                  className={`min-h-11 shrink-0 whitespace-nowrap rounded-full border px-3.5 text-[13px] font-medium ${
                    dollarAxis
                      ? 'border-fg bg-fg text-bg'
                      : 'border-line-strong text-fg-2 hover:text-fg'
                  }`}
                >
                  {dollarAxis ? 'Hide the $ scale' : 'Show the $ scale'}
                </button>
              )}
              <button
                type="button"
                aria-pressed={armed}
                onClick={() => setArmed((a) => !a)}
                className={`min-h-11 shrink-0 whitespace-nowrap rounded-full border px-3.5 text-[13px] font-medium ${
                  armed ? 'border-fg bg-fg text-bg' : 'border-line-strong text-fg-2 hover:text-fg'
                }`}
              >
                {armed ? 'Tap the chart to place a line' : 'Draw a line'}
              </button>
              {indicatorsServed ? (
                <button
                  type="button"
                  aria-expanded={indicatorsOpen || layers.length > 0}
                  onClick={() => setIndicatorsOpen((o) => !o)}
                  className="border-line-strong text-fg-2 hover:text-fg min-h-11 shrink-0 whitespace-nowrap rounded-full border px-3.5 text-[13px] font-medium"
                >
                  Indicators{layers.length > 0 ? ` · ${layers.length}` : ''}
                </button>
              ) : null}
            </div>

            {/* A compact menu, as in the design's header: the chips show when
              asked for, and stay while any indicator is on. */}
            {indicatorsServed && (indicatorsOpen || layers.length > 0) ? (
              <div
                role="group"
                aria-label="Indicators"
                className="border-line flex flex-wrap items-center gap-1.5 border-b px-3 py-2"
              >
                {INDICATOR_LAYERS.map((layer) => {
                  const on = layers.includes(layer.id);
                  return (
                    <button
                      key={layer.id}
                      type="button"
                      aria-pressed={on}
                      onClick={() =>
                        setLayers((current) =>
                          on
                            ? current.filter((id) => id !== layer.id)
                            : LOWER_PANE.includes(layer.id)
                              ? [...current.filter((id) => !LOWER_PANE.includes(id)), layer.id]
                              : [...current, layer.id],
                        )
                      }
                      className={`min-h-11 rounded-full border px-3 text-[13px] font-medium ${
                        on
                          ? 'border-fg bg-fg text-bg'
                          : 'border-line-strong text-fg-2 hover:text-fg'
                      }`}
                    >
                      {layer.label}
                    </button>
                  );
                })}
                <span className="text-fg-3 text-xs">
                  Same maths as your rules. Indicators describe the past, not a forecast.
                </span>
              </div>
            ) : null}

            {loaded === null ? (
              <p className="text-fg-2 px-3 py-16 text-center text-sm">
                {failed ?? 'Loading prices…'}
              </p>
            ) : (
              <div ref={chartBox}>
                <FortChart
                  height={phoneHeight}
                  symbol={spec.id}
                  candles={loaded.candles}
                  markers={loaded.markers}
                  indicators={activeIndicators}
                  tickSize={loaded.tickSize}
                  priceDecimals={tickDecimals(loaded.tickSize)}
                  orderLines={orderLines}
                  showDollarAxis={dollarAxis || loaded.rupeeTicks === undefined}
                  rupeeTicks={loaded.rupeeTicks}
                  band={
                    // Price geometry only (dollars a unit, as the lines are): drawn
                    // once the lines are, whose stop sits a typical move away, so
                    // the band is in view on every timeframe.
                    lines === null || loaded.typicalMove === undefined
                      ? undefined
                      : {
                          low: Number(view?.markPrice) - Number(loaded.typicalMove),
                          high: Number(view?.markPrice) + Number(loaded.typicalMove),
                        }
                  }
                  lastPrice={
                    view?.markPaise === undefined
                      ? undefined
                      : {
                          price: Number(view.markPrice),
                          label: <MoneyText paise={view.markPaise} whole />,
                        }
                  }
                  liveBar={shownLiveBar}
                  onDrag={onDrag}
                  onDragEnd={onDragEnd}
                  drawings={drawings}
                  onPlaceDrawing={
                    armed
                      ? (price) => {
                          setDrawings((d) => [...d, price]);
                          setArmed(false);
                        }
                      : undefined
                  }
                />
              </div>
            )}

            <p className="text-fg-3 border-line flex flex-wrap gap-x-4 border-t px-3 py-2 text-xs">
              <span>
                {side === null
                  ? 'Pick Buy or Sell to draw your lines.'
                  : 'Drag the entry, or its pill. The stop and target follow your size.'}
              </span>
              {loaded?.typicalMovePaise === undefined ? null : (
                <span>
                  Average daily range, high to low over the last 14 days, about{' '}
                  <b className="text-fg-2">
                    <MoneyText paise={loaded.typicalMovePaise} whole />
                  </b>{' '}
                  a unit{side === null ? '' : ' (the shaded band)'}. The News page’s typical day is
                  a different measure: the usual close-to-close move.
                </span>
              )}
              <span className="sm:ml-auto">
                Charts by TradingView&rsquo;s Lightweight Charts. Prices are live; this account is
                paper.
              </span>
            </p>
          </section>

          <WhatsHappening
            instrument={spec.id}
            context={context}
            typicalMovePaise={loaded?.typicalMovePaise}
          />
        </div>

        {/*
         * The side card. On a phone it is a bottom sheet sitting above the tab
         * bar; the page leaves room for its closed height.
         */}
        <aside
          aria-label="Trade panel"
          data-kisa="chart-side"
          style={
            tabBar === null ? undefined : ({ '--tab-bar-height': `${tabBar}px` } as CSSProperties)
          }
          className="max-[47.5rem]:border-line-strong max-[47.5rem]:bg-raised max-[47.5rem]:shadow-lift max-[47.5rem]:fixed max-[47.5rem]:inset-x-0 max-[47.5rem]:bottom-[var(--tab-bar-height,calc(58px+env(safe-area-inset-bottom)))] max-[47.5rem]:z-20 max-[47.5rem]:max-h-[70vh] max-[47.5rem]:gap-0 max-[47.5rem]:overflow-y-auto max-[47.5rem]:rounded-t-[24px] max-[47.5rem]:border-t flex min-w-0 flex-col gap-3"
        >
          {/* The phone handle. Collapsed it is one line: Buy and Sell before a
              side is picked, then what he could lose and make. */}
          <div className="bg-raised min-[47.5625rem]:hidden sticky top-0 z-10 flex min-h-14 w-full items-center gap-2 py-2 pl-5 pr-4">
            <button
              type="button"
              aria-expanded={sheetOpen}
              aria-controls={sheetId}
              aria-label={sheetOpen ? 'Close the trade panel' : 'Open the trade panel'}
              onClick={() => setSheetOpen(!sheetOpen)}
              className="flex min-h-11 min-w-0 flex-1 items-center gap-2 text-left"
            >
              <span className="min-w-0 flex-1">
                <span className="block truncate text-[15px] font-semibold">
                  {side === null ? `Trade ${spec.plainName}` : `${spec.plainName}, ${sideWord}`}
                </span>
                <span className="text-fg-2 block truncate text-[13px]">
                  {preview === null ? (
                    side === null ? (
                      'Paper · pick a side'
                    ) : (
                      'Working out your figures…'
                    )
                  ) : (
                    <>
                      Lose{' '}
                      <b className="text-down">
                        <MoneyText paise={preview.maxLossPaise} whole round="up" />
                      </b>{' '}
                      · make{' '}
                      <b className="text-up">
                        +<MoneyText paise={preview.targetGainPaise} whole round="down" />
                      </b>
                    </>
                  )}
                </span>
              </span>
              <span aria-hidden="true" className="text-fg-3">
                {sheetOpen ? '▾' : '▴'}
              </span>
            </button>
            {side === null && !sheetOpen ? (
              <div role="group" aria-label="Pick a side" className="flex shrink-0 gap-1.5">
                {(
                  [
                    ['buy', 'Buy', 'border-up text-up'],
                    ['sell', 'Sell', 'border-down text-down'],
                  ] as const
                ).map(([value, label, tone]) => (
                  <button
                    key={value}
                    type="button"
                    disabled={state.newEntriesBlocked || loaded === null}
                    onClick={() => start(value)}
                    className={`rounded-control bg-surface min-h-11 min-w-14 border px-3 text-[14px] font-semibold disabled:opacity-50 ${tone}`}
                  >
                    {label}
                  </button>
                ))}
              </div>
            ) : null}
          </div>

          <div
            id={sheetId}
            className={`max-[47.5rem]:px-4 max-[47.5rem]:pb-32 flex flex-col gap-3 ${
              sheetOpen ? '' : 'max-[47.5rem]:hidden'
            }`}
          >
            {state.note === undefined ? null : (
              <Callout tone="warning" icon="clock">
                {state.note}
              </Callout>
            )}

            <div className="rounded-card border-line-strong bg-raised shadow-lift max-[47.5rem]:border-0 max-[47.5rem]:p-0 max-[47.5rem]:shadow-none flex flex-col gap-4 border p-5">
              <div className="flex items-start justify-between gap-3">
                <div>
                  <p className="text-fg-3 text-xs font-semibold uppercase tracking-[0.08em]">
                    Your trade, from the chart
                  </p>
                  <h2 className="text-[20px] font-bold leading-tight">
                    {preview?.title ?? `${spec.plainName}, ${sideWord}`}
                  </h2>
                </div>
                <Pill tone="neutral">Paper · not real money</Pill>
              </div>

              <div role="group" aria-label="Direction" className="grid grid-cols-2 gap-2">
                {(
                  [
                    ['buy', 'Buy', 'gain if it rises'],
                    ['sell', 'Sell', 'gain if it falls'],
                  ] as const
                ).map(([value, label, sub]) => (
                  <button
                    key={value}
                    type="button"
                    aria-pressed={side === value}
                    disabled={state.newEntriesBlocked || loaded === null}
                    onClick={() => start(value)}
                    className={`rounded-control flex min-h-12 flex-col items-center justify-center border px-3 py-1.5 text-[15px] font-semibold disabled:opacity-50 ${
                      side === value
                        ? value === 'buy'
                          ? 'border-up bg-up text-white'
                          : 'border-down bg-down text-white'
                        : 'border-line-strong bg-surface text-fg'
                    }`}
                  >
                    {label}
                    <small className="text-xs font-normal opacity-80">{sub}</small>
                  </button>
                ))}
              </div>
              {state.newEntriesBlocked ? <p className="text-amber text-xs">{state.note}</p> : null}

              {side === null ? (
                <p className="text-fg-2 text-[13px] leading-snug">
                  Pick a side and Fortitude draws your entry at the live price, with your stop from
                  sign-up and a target placed by the size you choose.
                </p>
              ) : (
                <>
                  {sized === null ? null : <StopAndTarget sized={sized} pending={pending} />}
                  <SizingControls trade={trade} />
                  <SizedResult trade={trade} name={spec.plainName.replace(/\s*\(.*\)$/, '')} />
                  {preview === null ? null : (
                    <p className="rounded-kisa bg-high text-fg-2 flex gap-2.5 px-4 py-3 text-[13px] leading-snug">
                      <span
                        aria-hidden="true"
                        className="bg-fg text-bg inline-flex size-5 shrink-0 items-center justify-center rounded-full text-[11px] font-bold"
                      >
                        ₹
                      </span>
                      <span>
                        Most you can lose on a trade is your per-trade limit,{' '}
                        <MoneyText paise={preview.requestedMaxLossPaise} whole />. Drag the entry to
                        set your price; the stop and target move with it.
                      </span>
                    </p>
                  )}
                </>
              )}

              {pending ? (
                <p role="status" className="text-fg-3 text-xs">
                  Working out the new figures…
                </p>
              ) : null}
              {note === undefined ? null : (
                <p role="alert" className="text-down text-[13px]">
                  {note}
                </p>
              )}
              {failedSizing === null || preview === null ? null : (
                <p className="text-amber text-[13px]">{failedSizing}</p>
              )}
              {side === null ? null : (
                <>
                  <EventNote context={context} onCancel={clear} />
                  <div className="flex flex-wrap gap-2">
                    <Link
                      href={reviewHref}
                      aria-disabled={!canReview}
                      className={`rounded-control bg-accent hover:bg-accent-deep shadow-go inline-flex min-h-12 flex-1 items-center justify-center px-5 text-[15px] font-semibold text-white ${
                        canReview ? '' : 'pointer-events-none opacity-50'
                      }`}
                    >
                      Review
                    </Link>
                    <button
                      type="button"
                      onClick={clear}
                      className="rounded-control border-line-strong text-fg-2 hover:text-fg min-h-12 border px-4 text-sm"
                    >
                      Clear the lines
                    </button>
                  </div>
                  <p className="text-fg-3 text-center text-xs">
                    Review opens the full card. Nothing is placed until you slide.
                  </p>
                </>
              )}

              <Link
                href="/trade/ticket"
                className="text-link hover:text-link-hover inline-flex min-h-11 items-center justify-center text-[13px] font-medium"
              >
                Use Simple trade instead
              </Link>
            </div>

            {drawings.length === 0 ? null : (
              <div className="panel p-4">
                <h2 className="mb-2 text-sm font-semibold">Your lines</h2>
                <p className="text-fg-3 mb-2 text-xs">Kept on this page only.</p>
                <ul className="flex flex-col gap-2">
                  {drawings.map((price) => (
                    <li key={price} className="flex flex-wrap items-center gap-2 text-[13px]">
                      <span className="num mr-auto">
                        ${price.toFixed(tickDecimals(spec.tickSize))}
                      </span>
                      <button
                        type="button"
                        disabled
                        title="The rule composer arrives with plain-words rules"
                        className="rounded-control border-line-faint text-fg-3 min-h-11 border px-3 text-xs disabled:opacity-60"
                      >
                        Start a rule
                      </button>
                      <button
                        type="button"
                        onClick={() => setDrawings((d) => d.filter((p) => p !== price))}
                        className="rounded-control border-line-faint text-fg-2 hover:text-fg min-h-11 border px-3 text-xs"
                      >
                        Remove
                      </button>
                    </li>
                  ))}
                </ul>
              </div>
            )}
          </div>
        </aside>
      </div>
    </div>
  );
}

/**
 * The rupee figure on a line's pill. The rounding matches the card's, so the
 * same figure never reads as two numbers on one screen: the loss rounds up,
 * what he could make rounds down.
 */
function Figure({
  name,
  price,
  paise,
  pending,
  label,
  sign,
  round,
}: {
  name: string;
  /** The line's price in rupees a unit (integer paise), once the engine has priced it. */
  price: string | undefined;
  paise: string | undefined;
  pending: boolean;
  label?: string;
  sign?: '+' | '−';
  round?: 'up' | 'down';
}) {
  const head =
    price === undefined ? (
      name
    ) : (
      <>
        {name} <MoneyText paise={price} whole />
      </>
    );
  if (paise === undefined) return <span className="opacity-70">{head} …</span>;
  return (
    <span className={pending ? 'opacity-60' : undefined}>
      {head} · {sign}
      <MoneyText paise={paise} whole round={round} />
      {label === undefined ? null : ` ${label}`}
      {pending ? <span aria-hidden="true"> ·</span> : null}
    </span>
  );
}

/**
 * The live price, rupees first (rule 1): the api's rupees per unit, with the
 * dollar price one tap behind. Without a rupee figure from the server (an older
 * api, or no fresh rate) the dollar price is shown and labelled as such; the
 * browser never converts one into the other.
 */
function PriceInRupees({ markPaise, dollars }: { markPaise?: string; dollars: string }) {
  const [showDollars, setShowDollars] = useState(false);
  if (markPaise === undefined) {
    return (
      <span className="num text-fg text-[26px] font-semibold">
        {`$${dollars}`} <span className="text-fg-3 text-xs font-normal">in dollars</span>
      </span>
    );
  }
  return (
    <button
      type="button"
      aria-expanded={showDollars}
      onClick={() => setShowDollars((s) => !s)}
      title="Tap for the price in dollars"
      className="inline-flex min-h-11 items-baseline gap-2 text-left"
    >
      <span className="money text-fg text-[26px] font-semibold">
        <MoneyText paise={markPaise} whole />
      </span>
      <span className="num text-fg-3 text-[13px]">
        {showDollars ? `$${dollars} a unit` : 'a unit · tap for $'}
      </span>
    </button>
  );
}
