# 0015. Switched-on strategies and rules trade on paper (off by default)

Date: 2026-12-25

## Status

Accepted. Built behind `STRATEGY_RUNS_ENABLED`, which ships **off**.

## Context

Switching on a strategy or a rule saved a signed run, and nothing read the run
afterwards. Three things would also have stopped a run from trading:

- `instrument_owners` was claimed and never given back, so one manual gold trade
  kept every strategy off gold for good.
- Some strategies only ever enter while their market is shut, and the risk
  engine refuses that every time.
- The card builder adds a default target, which the backtest does not have.

## Decision

```
candle closes -> worker decides -> strategy_signals row
  -> engine loop -> card -> 8 checks -> approval -> 8 checks -> paper venue
```

**One copy of the decision.** `lab/signals.py::Decider` is used by the backtest
and by live runs, on the backtest's own candle source. No model is involved.

**The worker decides and never trades.** The `strategy_signals` job runs every
minute on its own queue, `signals`, so slow news jobs cannot hold it up. It
writes rows in `strategy_signals` and keeps its place in `strategy_run_state`.

- It judges closed candles only.
- The first trade needs a fresh signal. A condition already true at switch-on
  has to turn false and true again.
- After downtime, missed candles still move the re-entry latch, but a late entry
  is recorded as skipped: over 60 minutes on daily bars, over 10 on hourly and
  15-minute bars (Assumption). An exit is never too late.

**The engine trades, through the existing `TradeService`.** The loop
`strategy_signals` (`trading/strategy_runs.py`) runs every 5 seconds
(Assumption), takes up to 200 signals (Assumption), and does exits first. Each
signal is one transaction under the trader's lock. The signal must still be
`pending`, and the run, its mandate and its limits are read again there.

**He picks how entries happen,** and the signed mandate records it.

- *Place trades for me* (`automatic`): approved on the mandate, only while the
  run is running, unexpired and its mandate says the same thing. A trade outside
  the mandate becomes a question to him. Any other block is skipped with a reason.
  If prices are not live it tries again until the entry is too late.
- *Ask me each time* (`confirm_each`): an alert opens `/automate/review/<id>`.
  The engine writes run alerts and cannot push, so the worker job `alerts_push_runs` sends them
  to the phone every 30 seconds; ones raised in quiet hours go out with the 07:00 sweep.
  Opening it builds a card at the live price, and his slide approves it. It waits
  60 minutes (daily) or 10 (intraday). A signal raised in quiet hours waits until
  09:00 IST (Assumption). It is withdrawn if the reason to enter goes first.

**Exits close by themselves.** When the strategy's exit rule is met, the engine
cancels what is left of the run's entry and closes the run's own trade. Old
prices, STOP, a pause, a switch-off or an expiry do not block it. The position
records `exit_reason = 'strategy'`.

**Limits.** A trade must pass the run's signed limits and the account's; the
stricter one stops it. An entry cannot be stored without a stop, and no target is
added for a strategy that has none.

**Market ownership is given back** once a trader has no open position and no live
entry on a market. `app.release_idle_instruments` is the only way a claim is
removed; no runtime role can delete from the table.

**What cannot trade is refused at switch-on** (`strategies.cannot_run`):

- anything, while the setting is off;
- a run that only enters while its market is shut
  (`lab/rules.py::enters_only_when_shut`): a US-stock market on daily bars, which
  decides at 00:00 UTC after the close, or one that always buys at the close.

## Consequences

- **Turning the setting off stops strategy exits as well as entries.** Stops and
  targets stay. List the open strategy trades before turning it off.
- An expired, paused or switched-off run makes no new entries, but its exit rule
  still closes a trade it has open.
- STOP withdraws waiting signals and pauses runs. Open trades and their stops
  are left alone.
- A signal is unique per run, case, kind and candle, so a restart or a repeated
  job cannot trade twice.
- A run holds its market while it has a trade open, so he cannot trade that
  market by hand until it closes, and the other way round.
- The thesis agent is unchanged: it always asks (D8).
