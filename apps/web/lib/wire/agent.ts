/**
 * The wire shapes S22–S24 read (Module 9: thesis agent).
 *
 * Three properties of these types are the safety design, not the data model:
 *
 * 1. **No automatic.** Q18 holds agent-originated trades at confirm-each for
 *    the whole beta, so there is no approval field to set and no toggle to
 *    build. An injection that produced an *in-mandate* proposal would pass
 *    every code check; in confirm-each a human still slides, and that is the
 *    only thing standing between the two. `MandateDefaults.approvalNote` says
 *    so on screen.
 * 2. **A proposal carries no money.** `agent_proposal.v1` has no size, no
 *    leverage and no `_paise` field, because code sizes it from the mandate.
 *    `Proposal` here mirrors that: the thesis and the invalidation are words,
 *    and every rupee figure sits on the trade card code built.
 * 3. **An impact line is parts, not a sentence**, so a rupee inside it is still
 *    integer paise rendered by `<MoneyText/>`.
 */

import type { NudgeCostPart, Paise } from '../contracts';

/** The api's event types (`fortitude_agent.domain.EVENT_TYPES`). */
export type EventKind = 'FOMC' | 'CPI' | 'JOBS' | 'EIA' | 'OPEC' | 'RBI' | 'EARNINGS';

export interface EventTypeOption {
  kind: EventKind;
  /** "US interest-rate decision" — never the acronym on its own. */
  name: string;
  /** One sentence, in plain words. */
  description: string;
  /** The instruments this event type watches by default. */
  defaultInstruments: string[];
}

/** The mandate he signs (`mandate.v1`), with every figure from the server. */
export interface MandateDefaults {
  eventTypes: EventTypeOption[];
  instruments: { id: string; name: string }[];
  budgetPaise: Paise;
  maxBudgetPaise: Paise;
  perTradePaise: Paise;
  dailyLossPaise: Paise;
  totalLossPaise: Paise;
  maxLeverage: number;
  openPositions: number;
  tradesPerDay: number;
  expiryDays: number;
  /** Q18's sentence: confirm-each for the whole beta, and why. */
  approvalNote: string;
  /** What the agent cannot do, in his words. */
  cannotDo: string[];
  /** "Nothing scheduled yet. Next: CPI on 11 Dec." */
  nextEventNote?: string;
  /** Set when an instrument he picked already has an owner. */
  blockReason?: string;
  /** The mandate he already signed, if any. Absent in the stand-in. */
  current?: MandateCurrent | null;
}

/** The mandate in force, as `GET /v1/agent/mandate` reports it. */
export interface MandateCurrent {
  status: string;
  version: number;
  /** ISO times, shown in India by the screen. */
  signedAt: string | null;
  expiresAt: string | null;
  /** Event kinds and instrument ids, as signed. */
  eventTypes: string[];
  instruments: string[];
  budgetPaise: Paise | null;
  /** The limits it was signed with, from code. Null on an answer that lacks one. */
  perTradePaise: Paise | null;
  dailyLossPaise: Paise | null;
  totalLossPaise: Paise | null;
  maxLeverage: number | null;
  openPositions: number | null;
  tradesPerDay: number | null;
}

/** What the server says about the limits he picked, before he signs. */
export interface MandatePreview {
  budgetPaise: Paise;
  perTradePaise: Paise;
  dailyLossPaise: Paise;
  totalLossPaise: Paise;
  worstDayPaise: Paise;
  expiryDays: number;
  allowed: boolean;
  blockReason?: string;
}

/** The signed answer: a version exists only because the server made one. */
export interface MandateSigned {
  version: number;
  message: string;
}

/** One likely outcome: words only, no odds, and the rupee effect from code. */
export interface Outcome {
  id: string;
  /** The model's words, from the facts bundle. No probability, ever. */
  text: string;
  /** What it would do to his open positions, at the typical past move. */
  typicalImpact: NudgeCostPart[];
  /** And at the worst of the last N similar events. */
  worstImpact: NudgeCostPart[];
}

/** The agent's proposal. No size, no leverage, no rupee field (A3). */
export interface Proposal {
  kind: 'hedge' | 'trade' | 'nothing';
  instrument: string;
  side: 'buy' | 'sell';
  /** Up to 160 characters, the model's words. */
  thesis: string;
  /** Both sides, one line each. */
  forIt: string;
  againstIt: string;
  /** "Gold closes below $4,010" — code-checkable, and code watches it. */
  invalidation: string;
  /** `price_cross`, `time` or `event_result`. */
  invalidationKind: 'price_cross' | 'time' | 'event_result';
  /** Set when the agent does not own the instrument: a reduce-only close. */
  reduceOnlyNote?: string;
  /** The trade card code built from it, placed through `POST /v1/orders`. */
  cardId?: string;
}

export interface EventCardResponse {
  id: string;
  /** "US inflation figures (CPI)". */
  name: string;
  kind: EventKind;
  /** IST wall clock, as the server formatted it. */
  atIst: string;
  /** "in 2 hours", from the server's clock. */
  countdown: string;
  /** `event_24h` or `event_2h`; null for a re-check outside the two slots. */
  slot: 'event_24h' | 'event_2h' | null;
  instrument: string;
  outcomes: Outcome[];
  /** "Gold moved 1.4% on average after the last 8 of these." */
  pastMoves: string;
  /** True under 4 similar events: "Too few past events". */
  pastMovesTooFew: boolean;
  /** His own fills within 30 minutes of past events; null under 3. */
  hisEventTrades: string | null;
  /**
   * A7. The source and time are shown whenever the server sends them; today's
   * event card stores the line alone, and the screen does not invent the rest.
   */
  wallets: { text: string; source?: string; at?: string }[];
  /** Null means "Nothing to do", which is a real answer. */
  proposal: Proposal | null;
  nothingNote?: string;
  /** Shown when the screen flagged an instruction found in an input (A5). */
  ignoredInstruction?: string;
  /** The trade card code built from the proposal, or null with the proposal. */
  cardTitle?: string;
  cardSubtitle?: string;
  maxLossPaise?: Paise;
  maxGainPaise?: Paise;
  costToHoldPaisePerDay?: Paise;
  safetyLine?: string;
  details?: { key: string; value?: string; paise?: Paise }[];
  expiresInSeconds?: number;
}

export type ActivityKind = 'proposed' | 'rejected' | 'placed' | 'event_card' | 'noop';

export interface ActivityRow {
  id: string;
  kind: ActivityKind;
  /** IST, as the server formatted it. */
  at: string;
  /** One sentence. A rejection names the rule that blocked it. */
  text: string;
  /** The order or card to open, when there is one. */
  href?: string;
  /** "14 checks, no action" collapses into one line. */
  count?: number;
  /** A rupee result, where the row has one. */
  paise?: Paise;
}

export interface ActivityResponse {
  rows: ActivityRow[];
  /** Shown when the feed is empty. */
  emptyNote: string;
  /** The filters the server supports. */
  filters: { id: 'all' | 'proposals' | 'blocks' | 'orders'; label: string }[];
}
