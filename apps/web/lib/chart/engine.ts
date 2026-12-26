/**
 * The one seam between Module 4's screens and whichever chart library draws
 * the candles (T13).
 *
 * Spec 04: "All chart code sits behind one component `<FortChart>` and one
 * interface `ChartEngine`, so KLineChart (Apache 2.0) can replace it without
 * touching screens." Nothing above this file imports `lightweight-charts`, and
 * the same contract test runs against any implementation.
 *
 * The order lines are deliberately **not** in here. They are drawn on an
 * overlay of our own, over the coordinates this interface reports, because
 * dragging them has to obey the stop rules and because no library's price line
 * carries a rupee figure. See `components/chart/order-lines.tsx`.
 */

import type { CandleWire, ChartMarker, IndicatorKey } from '../contracts';

export interface ChartEngineOptions {
  /**
   * The library's own attribution mark. Lightweight Charts is Apache-2.0 and
   * asks for it to stay on; spec 04 requires it on every chart page.
   */
  attribution: boolean;
  /** Decimals a price is drawn with, from the instrument's tick size. */
  priceDecimals: number;
  /** Minimum tick, so the price scale does not invent precision. */
  minMove: number;
}

/** Where a price or a time sits in the drawing area, in CSS pixels. */
export interface ChartGeometry {
  priceToY(price: number): number | null;
  yToPrice(y: number): number | null;
  timeToX(time: number): number | null;
  /** Width of the price scale on the right, which the overlay must avoid. */
  rightOffset(): number;
}

export interface ChartEngine extends ChartGeometry {
  setCandles(candles: CandleWire[]): void;
  /**
   * Redraw the newest bar, or open a new one after it, without resetting the
   * view (`setCandles` refits it). For the live price at the right edge.
   */
  updateBar(bar: CandleWire): void;
  /** `null` removes the series. */
  setIndicator(key: IndicatorKey, values: (number | null)[] | null): void;
  setMarkers(markers: ChartMarker[]): void;
  /**
   * Prices the vertical scale must keep in view, or `null` to let it follow
   * the candles alone.
   *
   * The three order lines are not a series, so nothing about them reaches the
   * price scale — and on the default 1-minute chart a stop one day's typical
   * move away is well outside the few minutes on screen. Without this the
   * trader draws a stop he cannot see, which is the opposite of the point.
   */
  setPriceAnchors(prices: number[] | null): void;
  /**
   * How the vertical scale is drawn. `dollars` is the library's own scale and
   * last-price tag. `rupees` keeps the scale's column and its width but leaves
   * its labels blank, and turns off the library's grid and crosshair price: the
   * screen draws round-rupee labels and lines there itself (rule 1), at prices the
   * server placed. The browser may not convert a dollar price into rupees.
   */
  setPriceScale(mode: 'dollars' | 'rupees'): void;
  /** Called whenever the visible range, the size or the price scale moves. */
  onRedraw(listener: () => void): void;
  destroy(): void;
}

export interface ChartEngineFactory {
  name: string;
  create(container: HTMLElement, options: ChartEngineOptions): ChartEngine;
}

/** Which indicators draw on the price pane rather than below it. */
export const OVERLAY_INDICATORS: readonly IndicatorKey[] = [
  'sma20',
  'ema20',
  'bb_upper',
  'bb_middle',
  'bb_lower',
  'vwap',
];

/** What a trader can switch on, and what each one draws. Fixed defaults only. */
export const INDICATOR_LAYERS: readonly {
  id: string;
  label: string;
  keys: readonly IndicatorKey[];
}[] = [
  { id: 'sma', label: 'SMA 20', keys: ['sma20'] },
  { id: 'ema', label: 'EMA 20', keys: ['ema20'] },
  { id: 'bollinger', label: 'Bollinger 20, 2', keys: ['bb_upper', 'bb_middle', 'bb_lower'] },
  { id: 'vwap', label: 'VWAP', keys: ['vwap'] },
  { id: 'rsi', label: 'RSI 14', keys: ['rsi14'] },
  { id: 'macd', label: 'MACD 12/26/9', keys: ['macd', 'macd_signal', 'macd_hist'] },
];
