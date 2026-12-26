import { describe, expect, it } from 'vitest';

import { BAR_SECONDS, foldLivePrice } from '../lib/chart/live-bar';

const bar = { time: 1_800_000_000 - (1_800_000_000 % 60), open: 10, high: 12, low: 9, close: 11 };

describe('foldLivePrice: the chart right edge follows the live price', () => {
  it('widens the bar the price falls in and closes it at the price', () => {
    expect(foldLivePrice(bar, 13, bar.time + 30, 60)).toEqual({ ...bar, high: 13, close: 13 });
    expect(foldLivePrice(bar, 8, bar.time + 59, 60)).toEqual({ ...bar, low: 8, close: 8 });
  });

  it('opens a new bar at the price once the old one has ended', () => {
    expect(foldLivePrice(bar, 11.5, bar.time + 125, 60)).toEqual({
      time: bar.time + 120,
      open: 11.5,
      high: 11.5,
      low: 11.5,
      close: 11.5,
    });
  });

  it('never draws a price behind the newest stored bar', () => {
    expect(foldLivePrice(bar, 11, bar.time - 1, 60)).toBeNull();
  });

  it('refuses a price that is not a price', () => {
    expect(foldLivePrice(bar, Number.NaN, bar.time + 1, 60)).toBeNull();
    expect(foldLivePrice(bar, 0, bar.time + 1, 60)).toBeNull();
  });

  it('starts a series when there are no stored bars', () => {
    expect(foldLivePrice(undefined, 5, 3_700, BAR_SECONDS['1h'])).toEqual({
      time: 3_600,
      open: 5,
      high: 5,
      low: 5,
      close: 5,
    });
  });
});
