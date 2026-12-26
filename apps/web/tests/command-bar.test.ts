import { describe, expect, it } from 'vitest';

import { matchCommand, searchCommands } from '../lib/command-match';
import { INSTRUMENTS } from '../lib/instruments';

/** The command bar navigates by code, to real routes and real instruments only. */

const href = (text: string) => matchCommand(text)?.href ?? null;

describe('command bar matching', () => {
  it('sends the examples to the right screens', () => {
    expect(href('gold')).toBe('/trade/chart/gold');
    expect(href('positions')).toBe('/positions');
    expect(href('stop')).toBe('/stop');
    expect(href('news')).toBe('/news');
  });

  it('ignores case and spacing', () => {
    expect(href('  GOLD ')).toBe('/trade/chart/gold');
    expect(href('My   Rules')).toBe('/rules');
  });

  it('finds every instrument by id, symbol and plain alias', () => {
    for (const i of INSTRUMENTS) {
      expect(href(i.id)).toBe(`/trade/chart/${i.id}`);
      expect(href(i.symbol)).toBe(`/trade/chart/${i.id}`);
    }
    expect(href('oil')).toBe('/trade/chart/crude');
    expect(href('nvidia')).toBe('/trade/chart/nvdax');
    expect(href('nasdaq')).toBe('/trade/chart/qqqx');
  });

  it('an instrument beats a screen word, and only navigates', () => {
    expect(href('buy gold')).toBe('/trade/chart/gold');
    expect(href('short tesla')).toBe('/trade/chart/tslax');
  });

  it('matches the start of a word but not a single letter', () => {
    expect(href('pos')).toBe('/positions');
    expect(href('silv')).toBe('/trade/chart/silver');
    expect(href('s')).toBeNull();
  });

  it('returns nothing rather than guessing', () => {
    expect(href('')).toBeNull();
    expect(href('what is the weather')).toBeNull();
  });
});

describe('command bar results list', () => {
  const hrefs = (text: string) => searchCommands(text).map((r) => r.href);

  it('lists the places the words could mean, best first', () => {
    expect(hrefs('lim')[0]).toBe('/limits');
    expect(hrefs('pos')).toContain('/positions');
    expect(hrefs('buy gold')[0]).toBe('/trade/chart/gold');
  });

  it('finds the calendar and quiet hours', () => {
    expect(hrefs('calendar')[0]).toBe('/news#news-calendar');
    expect(hrefs('cal')).toContain('/news#news-calendar');
    expect(hrefs('quiet hours')[0]).toBe('/settings#limits');
    expect(hrefs('quiet')[0]).toBe('/settings#limits');
  });

  it('offers the usual places for an empty box and says nothing for nonsense', () => {
    expect(searchCommands('').length).toBeGreaterThan(3);
    expect(searchCommands('s')).toEqual(searchCommands(''));
    expect(searchCommands('xyzzy')).toEqual([]);
  });

  it('never lists more than asked for', () => {
    expect(searchCommands('st', 3).length).toBeLessThanOrEqual(3);
  });
});
