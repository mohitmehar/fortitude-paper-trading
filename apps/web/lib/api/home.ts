/**
 * What home (S11) reads, one function per card, so each card can fail on its
 * own and say so without taking the rest of the screen with it.
 *
 * Server components only: every call goes through `apiGet`, which carries the
 * trader's cookie. Each decoder returns `null` for a shape it cannot read and
 * the caller turns that into "not available", never into a number.
 */

import { connection } from 'next/server';
import { cache } from 'react';

import { LOOKAHEAD_DAYS, decodeCalendar, type CalendarAnswer } from '../calendar';
import { moveBps, scalePrice } from '../server/prices';
import { decodeMeSettings } from './decode/trust';
import {
  decodeCandles,
  decodeInstruments,
  decodePositionList,
  type InstrumentRow,
  type PositionRow,
} from './decode/trade';
import { ApiError, apiGet } from './transport';
import { getAlerts } from './server';
import {
  decodeAccount,
  decodeAgentState,
  decodeFirstName,
  decodeStopRisk,
  decodeSummary,
  readHomeAlerts,
  type AgentState,
  type HomeAccount,
  type HomeAlerts,
  type HomeSummary,
  type StopRisk,
} from './decode/home';

export type { AgentState, HomeAccount, HomeAlerts, HomeSummary, StopRisk };

const UNREADABLE = 'The service sent something this app could not read.';

// ---------------------------------------------------------------------------
// The money card: `GET /v1/account`, the paper wallet's own figures
// ---------------------------------------------------------------------------

export async function getHomeAccount(): Promise<HomeAccount> {
  const account = decodeAccount(await apiGet('/v1/account'));
  if (account === null) throw new ApiError(502, '/v1/account', UNREADABLE);
  return account;
}

// ---------------------------------------------------------------------------
// Markets: the eight, with whether each is open now
// ---------------------------------------------------------------------------

export async function getHomeInstruments(): Promise<InstrumentRow[]> {
  const rows = decodeInstruments(await apiGet('/v1/instruments'));
  if (rows === null) throw new ApiError(502, '/v1/instruments', UNREADABLE);
  return rows;
}

// ---------------------------------------------------------------------------
// The one thing that needs him, and where the latest summary is
// ---------------------------------------------------------------------------

/** Once per request: the needs-you card and the summary card both read it. */
export const getHomeAlerts = cache(async (): Promise<HomeAlerts> => {
  return readHomeAlerts((await getAlerts(50)).rows);
});

// ---------------------------------------------------------------------------
// How he decides (G5), which picks what home leads with
// ---------------------------------------------------------------------------

export async function getDecide(): Promise<string | null> {
  return decodeMeSettings(await apiGet('/v1/me/settings')).decide;
}

// ---------------------------------------------------------------------------
// The summary: `GET /v1/summary/{day}`, as `fortitude_api.summary` built it
// ---------------------------------------------------------------------------

export async function getHomeSummary(day: string): Promise<HomeSummary> {
  const summary = decodeSummary(await apiGet('/v1/summary/{day}', { path: { day } }));
  if (summary === null) throw new ApiError(502, '/v1/summary/{day}', UNREADABLE);
  return summary;
}

// ---------------------------------------------------------------------------
// His first name, for the greeting, when the api has one
// ---------------------------------------------------------------------------

export const getHomeName = cache(async (): Promise<string | null> => {
  return decodeFirstName(await apiGet('/v1/me'));
});

// ---------------------------------------------------------------------------
// The Automate teaser: his rules, and whether the agent has a mandate
// ---------------------------------------------------------------------------

export async function getAgentState(): Promise<AgentState> {
  const state = decodeAgentState(await apiGet('/v1/agent/mandate'));
  if (state === null) throw new ApiError(502, '/v1/agent/mandate', UNREADABLE);
  return state;
}

// ---------------------------------------------------------------------------
// What is open, and what every stop would cost: `GET /v1/positions`, once
// ---------------------------------------------------------------------------

export interface HomePositions {
  rows: PositionRow[];
  /** Null when the stop figures could not be read; the rows still draw. */
  stops: StopRisk | null;
}

export const getHomePositions = cache(async (): Promise<HomePositions> => {
  const body = await apiGet('/v1/positions');
  const rows = decodePositionList(body);
  if (rows === null) throw new ApiError(502, '/v1/positions', UNREADABLE);
  return { rows, stops: decodeStopRisk(body) };
});

// ---------------------------------------------------------------------------
// The calendar (T6): the next events and whether New York is open
// ---------------------------------------------------------------------------

/** Once per request: the context card and the market tiles both read it. */
export const getHomeCalendar = cache(async (): Promise<CalendarAnswer> => {
  // Request time, not build time: the clock is read only once a request is here.
  await connection();
  const now = new Date();
  const answer = decodeCalendar(
    await apiGet('/v1/calendar', {
      query: {
        from: now.toISOString(),
        to: new Date(now.getTime() + LOOKAHEAD_DAYS * 86_400_000).toISOString(),
      },
    }),
  );
  if (answer === null) throw new ApiError(502, '/v1/calendar', UNREADABLE);
  return answer;
});

// ---------------------------------------------------------------------------
// The day's move per market: the last hourly close against 24 bars before it,
// the same reading the chart's context strip makes
// ---------------------------------------------------------------------------

export async function getMove24hBps(symbol: string): Promise<number | null> {
  const bars = decodeCandles(
    await apiGet('/v1/instruments/{symbol}/candles', {
      path: { symbol },
      query: { interval: '1h', range: '5d' },
    }),
  );
  if (bars === null || bars.length < 25) return null;
  const last = scalePrice(bars[bars.length - 1].close);
  const then = scalePrice(bars[bars.length - 25].close);
  return last === null || then === null ? null : moveBps(then, last);
}
