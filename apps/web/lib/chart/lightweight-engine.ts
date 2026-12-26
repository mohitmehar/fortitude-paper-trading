/**
 * `ChartEngine` on Lightweight Charts v5 (Apache-2.0), the only place in the
 * app that imports the library.
 *
 * Added as `lightweight-charts@5.2.1`, pinned exactly, with an entry in
 * `THIRD_PARTY_NOTICES.md`. The licence asks for its attribution mark, so
 * `attributionLogo` stays on, which spec 04 requires on every chart page.
 *
 * No drawing plugin. `lightweight-charts-drawing` is MIT and so would pass rule
 * 10, but spec 04 adopts a plugin only after a spike proving it drags lines and
 * zones on touch, and that spike cannot be run here. The order lines are drawn
 * on our own overlay instead, which is what spec 04's chart-stack section
 * expects anyway ("with dragging added by us").
 */

import {
  CandlestickSeries,
  createChart,
  createSeriesMarkers,
  HistogramSeries,
  LineSeries,
  LineStyle,
  type IChartApi,
  type ISeriesApi,
  type ISeriesMarkersPluginApi,
  type SeriesMarker,
  type Time,
} from 'lightweight-charts';

import type { CandleWire, ChartMarker, IndicatorKey } from '../contracts';
import { istCrosshair, istTick } from './labels';
import {
  OVERLAY_INDICATORS,
  type ChartEngine,
  type ChartEngineFactory,
  type ChartEngineOptions,
} from './engine';

/** Token values from `globals.css`; read once so the chart matches the app. */
function token(name: string, fallback: string): string {
  if (typeof window === 'undefined') return fallback;
  const value = getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  return value === '' ? fallback : value;
}

const STYLES: Record<IndicatorKey, { colour: string; dashed?: boolean; histogram?: boolean }> = {
  sma20: { colour: '#8ab8ff' },
  ema20: { colour: '#f5c46f' },
  rsi14: { colour: '#8ab8ff' },
  macd: { colour: '#8ab8ff' },
  macd_signal: { colour: '#f5c46f' },
  macd_hist: { colour: '#a9a9b2', histogram: true },
  bb_upper: { colour: '#a9a9b2', dashed: true },
  bb_middle: { colour: '#a9a9b2' },
  bb_lower: { colour: '#a9a9b2', dashed: true },
  vwap: { colour: '#2fbf71' },
};

/** Width of the price column when the screen writes its own rupee labels in it. */
const RUPEE_COLUMN = 76;

class LightweightEngine implements ChartEngine {
  private readonly chart: IChartApi;
  private readonly candles: ISeriesApi<'Candlestick'>;
  private readonly series = new Map<IndicatorKey, ISeriesApi<'Line'> | ISeriesApi<'Histogram'>>();
  private readonly observer: ResizeObserver | undefined;
  private markers: ISeriesMarkersPluginApi<Time> | undefined;
  private times: number[] = [];

  constructor(container: HTMLElement, options: ChartEngineOptions) {
    const line = token('--color-line', '#26262c');
    const fg = token('--color-fg-2', '#a9a9b2');

    this.chart = createChart(container, {
      layout: {
        background: { color: 'transparent' },
        textColor: fg,
        attributionLogo: options.attribution,
        fontFamily: 'Inter, system-ui, sans-serif',
        panes: { separatorColor: line, separatorHoverColor: line },
      },
      grid: { vertLines: { color: line }, horzLines: { color: line } },
      rightPriceScale: { borderColor: line, scaleMargins: { top: 0.12, bottom: 0.12 } },
      timeScale: {
        borderColor: line,
        timeVisible: true,
        secondsVisible: false,
        // India's clock, whatever the browser's zone is (rule 11).
        tickMarkFormatter: (time: Time, kind: number) => istTick(Number(time), kind),
      },
      localization: { timeFormatter: (time: Time) => istCrosshair(Number(time)) },
      crosshair: {
        vertLine: { color: fg, labelBackgroundColor: '#17171b' },
        horzLine: { color: fg, labelBackgroundColor: '#17171b' },
      },
      autoSize: true,
      handleScale: { axisPressedMouseMove: { price: false } },
    });

    this.candles = this.chart.addSeries(CandlestickSeries, {
      upColor: '#2fbf71',
      downColor: '#f0605d',
      borderUpColor: '#2fbf71',
      borderDownColor: '#f0605d',
      wickUpColor: '#2fbf71',
      wickDownColor: '#f0605d',
      priceFormat: {
        type: 'price',
        precision: options.priceDecimals,
        minMove: options.minMove,
      },
    });

    if (typeof ResizeObserver !== 'undefined') {
      this.observer = new ResizeObserver(() => this.notify());
      this.observer.observe(container);
    }
  }

  private listeners: (() => void)[] = [];

  private notify(): void {
    for (const listener of this.listeners) listener();
  }

  onRedraw(listener: () => void): void {
    this.listeners.push(listener);
    this.chart.timeScale().subscribeVisibleLogicalRangeChange(() => listener());
  }

  setCandles(candles: CandleWire[]): void {
    this.times = candles.map((c) => c.time);
    this.candles.setData(
      candles.map((c) => ({
        time: c.time as Time,
        open: c.open,
        high: c.high,
        low: c.low,
        close: c.close,
      })),
    );
    this.chart.timeScale().fitContent();
    this.notify();
  }

  updateBar(bar: CandleWire): void {
    const last = this.times.at(-1);
    if (last !== undefined && bar.time < last) return;
    this.candles.update({
      time: bar.time as Time,
      open: bar.open,
      high: bar.high,
      low: bar.low,
      close: bar.close,
    });
    if (last === undefined || bar.time > last) this.times = [...this.times, bar.time];
    this.notify();
  }

  setIndicator(key: IndicatorKey, values: (number | null)[] | null): void {
    const existing = this.series.get(key);
    if (values === null) {
      if (existing !== undefined) {
        this.chart.removeSeries(existing);
        this.series.delete(key);
      }
      return;
    }

    const style = STYLES[key];
    const overlay = OVERLAY_INDICATORS.includes(key);
    let target = existing;
    if (target === undefined) {
      const pane = overlay ? 0 : 1;
      target = style.histogram
        ? this.chart.addSeries(
            HistogramSeries,
            {
              color: style.colour,
              priceLineVisible: false,
              priceFormat: { type: 'price', precision: 4, minMove: 0.0001 },
            },
            pane,
          )
        : this.chart.addSeries(
            LineSeries,
            {
              color: style.colour,
              lineWidth: 2,
              lineStyle: style.dashed === true ? LineStyle.Dashed : LineStyle.Solid,
              priceLineVisible: false,
              lastValueVisible: false,
              crosshairMarkerVisible: false,
            },
            pane,
          );
      this.series.set(key, target);
    }

    target.setData(
      values.flatMap((value, index) =>
        value === null || this.times[index] === undefined
          ? []
          : [{ time: this.times[index] as Time, value }],
      ),
    );
    this.notify();
  }

  private anchors: ISeriesApi<'Line'> | undefined;

  setPriceAnchors(prices: number[] | null): void {
    if (prices === null || prices.length === 0 || this.times.length === 0) {
      this.anchors?.setData([]);
      this.notify();
      return;
    }
    if (this.anchors === undefined) {
      // Transparent, and out of the crosshair's way: its only job is to be
      // inside the data the price scale measures itself against.
      this.anchors = this.chart.addSeries(LineSeries, {
        color: 'rgba(0,0,0,0)',
        lineWidth: 1,
        priceLineVisible: false,
        lastValueVisible: false,
        crosshairMarkerVisible: false,
      });
    }
    const first = this.times[0] as Time;
    const last = this.times[this.times.length - 1] as Time;
    this.anchors.setData([
      { time: first, value: Math.min(...prices) },
      { time: last, value: Math.max(...prices) },
    ]);
    this.notify();
  }

  setMarkers(markers: ChartMarker[]): void {
    // The event marker is drawn on the overlay, not here: it sits in the
    // future, past the last candle, where a series marker has nothing to
    // attach to.
    const own: SeriesMarker<Time>[] = markers
      .filter((m) => m.kind !== 'event')
      .map((m) => ({
        time: m.time as Time,
        position: m.kind === 'entry' ? 'belowBar' : 'aboveBar',
        color: m.kind === 'entry' ? '#8ab8ff' : '#a9a9b2',
        shape: m.kind === 'entry' ? 'arrowUp' : 'arrowDown',
        text: m.text,
        size: 1,
      }));
    if (this.markers === undefined) {
      this.markers = createSeriesMarkers(this.candles, own);
    } else {
      this.markers.setMarkers(own);
    }
  }

  priceToY(price: number): number | null {
    return this.candles.priceToCoordinate(price);
  }

  yToPrice(y: number): number | null {
    return this.candles.coordinateToPrice(y);
  }

  timeToX(time: number): number | null {
    return this.chart.timeScale().timeToCoordinate(time as Time);
  }

  setPriceScale(mode: 'dollars' | 'rupees'): void {
    const rupees = mode === 'rupees';
    this.chart.applyOptions({
      rightPriceScale: { visible: true, minimumWidth: rupees ? RUPEE_COLUMN : 0 },
      // Blank labels keep the column; the screen writes the rupee ones.
      localization: { priceFormatter: rupees ? () => '' : undefined },
      grid: { horzLines: { visible: !rupees } },
      crosshair: { horzLine: { labelVisible: !rupees } },
    });
    this.candles.applyOptions({ lastValueVisible: !rupees });
    this.notify();
  }

  rightOffset(): number {
    return this.chart.priceScale('right').width();
  }

  destroy(): void {
    this.observer?.disconnect();
    this.listeners = [];
    this.chart.remove();
  }
}

export const lightweightChartEngine: ChartEngineFactory = {
  name: 'lightweight-charts',
  create(container, options) {
    return new LightweightEngine(container, options);
  },
};
