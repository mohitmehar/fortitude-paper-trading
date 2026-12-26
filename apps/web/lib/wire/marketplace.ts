/**
 * The wire shapes S17–S19 read (Module 7: lab and marketplace).
 *
 * Types only, like `lib/contracts.ts`: no logic and no arithmetic, so nothing
 * here can disagree with the server. Rupees cross as an **integer number of
 * paise in a string** and are rendered only by `<MoneyText/>`.
 *
 * The figures are the ones `services/worker/fortitude_worker/lab/card.py`
 * builds, in the order it builds them: worst month, deepest fall, then return
 * (PRD principle 5). The robustness lines are the gate's own wording, in
 * counts, never a bare percentage.
 *
 * Endpoints are filed in `docs/schema-requests/module-4.md`.
 */

import type { Paise } from '../contracts';

/** `lifecycle.Status`. Traders see Paper, Listed and Watch (D5 adds Paper). */
export type ListingStatus = 'Candidate' | 'Paper' | 'Listed' | 'Watch' | 'Retired';

/** `strategy_versions.gate_status`. */
export type GateStatus = 'not_run' | 'passed' | 'did_not_pass' | 'stale';

/** One row of the marketplace (S17). */
export interface StrategyRow {
  slug: string;
  name: string;
  /** The plain instrument name, never a venue symbol. */
  instrument: string;
  status: ListingStatus;
  /** "Paper, day 6 of 14" when the desk's forward check is still running. */
  statusLabel: string;
  version: number;
  worstMonthPaise: Paise;
  deepestFallPaise: Paise;
  /** After fees and funding. Never a sort key (M1). */
  returnPaise: Paise;
  /** Counts, from the gate: "1 in 5 resamples of the trades ended in a loss". */
  robustnessLine: string;
  trades: number;
  /**
   * The share of bootstrap resamples that made money, in basis points.
   *
   * The server's first sort key, carried so the order can be checked. It is
   * never shown: the card shows the counts instead.
   */
  robustnessBps: number;
  /**
   * Set when this trader cannot switch it on right now, with the server's one
   * sentence: the gate did not pass, it is still in its paper run, or he
   * already runs something on that market. Absent means he can.
   */
  blockedReason?: string;
  /**
   * Which of the two lists it belongs to: `bots` is "Backtested and standard
   * algo bots", `desk` is "Trading-desk style". Absent (an older api) means
   * unsectioned.
   */
  section?: StrategySection;
  /**
   * True when it is listed on its backtest alone, without the quality check.
   * Absent means not flagged.
   */
  backtestedOnly?: boolean;
}

export type StrategySection = 'bots' | 'desk';

export interface MarketplaceResponse {
  /** Already in the server's order: robustness, then deepest fall, then name. */
  strategies: StrategyRow[];
  /** Shown when fewer than 2 are Listed (M1 edge state). */
  note?: string;
}

/** A point on the rupee equity curve, pre-scaled by the server to 0–1000. */
export interface CurvePoint {
  /** Distance along the window, 0 at the first trade and 1000 at the last. */
  x: number;
  /** Equity, 0 at the window's low and 1000 at its high. */
  y: number;
}

/**
 * The equity curve with its deepest fall marked (M2, discuss 1).
 *
 * Scaled by the server on purpose: a browser that divided rupees to plot them
 * would be doing money arithmetic.
 */
export interface EquityCurve {
  points: CurvePoint[];
  /** The peak-to-trough span to mark, as indices into `points`. */
  deepestFallFrom: number;
  deepestFallTo: number;
  /** "Deepest fall: ₹3,400, Mar 2024 to Jun 2024". */
  caption: string;
}

/** One plain-words rule line, rendered by code from the validated spec. */
export interface RuleLine {
  kind: 'when' | 'then' | 'stop' | 'target' | 'signal_exit' | 'time_exit';
  text: string;
}

/** The strategy card (S18). Sections are read in this order, top to bottom. */
export interface StrategyCardResponse {
  slug: string;
  name: string;
  instrument: string;
  version: number;
  status: ListingStatus;
  statusLabel: string;
  /** D5: the sentence saying the 14-day forward check is not finished. */
  paperNote?: string;
  rules: RuleLine[];
  /** "Replicates: …" with the idea and its source link (principle 17). */
  replicates: { idea: string; url: string };
  /** "On a ₹25,000 account risking ₹500 a trade, over 3 years." */
  referenceLine: string;
  worstMonthPaise: Paise;
  deepestFallPaise: Paise;
  returnPaise: Paise;
  gateStatus: GateStatus;
  /** Two lines when the gate passed; the failed tests' reasons when it did not. */
  robustnessLines: string[];
  curve: EquityCurve;
  trades: number;
  /** "4 Nov 2023 to 4 Nov 2026". */
  period: string;
  feesPaise: Paise;
  fundingPaise: Paise;
  slippagePaise: Paise;
  /** "Funding is estimated for part of this period." and the like. */
  notes: string[];
  /** Data period, engine version, computed date, source of the history. */
  stamp: string;
  /** The fixed line. Never a forecast, never a recommendation. */
  pastResultsLine: string;
  /** False hides Switch on; `switchOnReason` says why in one sentence. */
  canSwitchOn: boolean;
  switchOnReason?: string;
}

/** What S19 needs before he signs. Every figure is the server's (M3). */
export interface SwitchOnDefaults {
  slug: string;
  name: string;
  /** Fixed by the strategy; he cannot change it. */
  instrument: string;
  version: number;
  budgetPaise: Paise;
  /** Most he can set the budget to: his free margin. */
  maxBudgetPaise: Paise;
  perTradePaise: Paise;
  /** 2% of budget (K1). A higher figure is refused by the server. */
  perTradeCapPaise: Paise;
  dailyLossPaise: Paise;
  dailyLossCapPaise: Paise;
  totalLossPaise: Paise;
  /** "Most you can lose in a day: ₹500" — the worst case, before he signs. */
  worstDayPaise: Paise;
  expiryDays: number;
  /** D14: he may pick "place trades for me" from the start. */
  automaticUnlocked: boolean;
  /** What "place trades for me" means, in the server's words. */
  automaticNote: string;
}

/** The only two approval modes (D14): ask me each time, or place trades for me. */
export type Approval = 'confirm_each' | 'automatic';

/**
 * What the server says about the limits he has typed so far (S19).
 *
 * Every figure is recomputed on the server from the rupees he entered, so the
 * form never multiplies a budget by a percentage to find a cap or the worst
 * day. `allowed` is the server's answer, not the form's.
 */
export interface SwitchOnPreview {
  slug: string;
  instrument: string;
  version: number;
  budgetPaise: Paise;
  perTradePaise: Paise;
  perTradeCapPaise: Paise;
  dailyLossPaise: Paise;
  dailyLossCapPaise: Paise;
  totalLossPaise: Paise;
  /** "Most you can lose in a day", shown before he signs (M3 step 5). */
  worstDayPaise: Paise;
  approval: Approval;
  /** Older answers leave these two out; absent means "unchanged", so the form keeps its own. */
  automaticUnlocked: boolean;
  automaticNote?: string;
  expiryDays: number;
  allowed: boolean;
  /** One plain sentence when a limit is above its K1 ceiling, or worse. */
  blockReason?: string;
}

/** The slide's answer (S19): a run exists only because the server made one. */
export interface SwitchedOn {
  runId: string;
  message: string;
}
