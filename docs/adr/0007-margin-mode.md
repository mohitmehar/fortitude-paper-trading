# 0007. Margin mode, isolated or cross, per trade

Date: 2026-11-13

## Status

Accepted for the build. The owner asked for it ("select margin mode per trade",
"add it as a toggle"). The numbers marked Assumption are in config.

## Context

Nothing in the product named a margin mode. Every position was isolated by
assumption, because `liquidation_price` computed `entry x (1 - 1/leverage +
mmr)`, which is the isolated case by definition.

## Decision

**One formula, one parameter.** The distance from entry to the forced close,
as a fraction of entry, is `backing / notional - mmr` in both modes. Isolated
is the case where the backing is the position's own margin, `notional /
leverage`, which gives today's `1/leverage - mmr` unchanged. Cross backs the
position with the account's free balance. `liquidation_price` takes an optional
`backing_to_notional`; leaving it out is the isolated case and follows the
identical arithmetic path, so no existing number moves. A test pins that across
a grid, digit for digit, against a frozen copy of the old function.

**Cross backing is the free balance less a walled-off reserve (Assumption).**
`cross_backing_paise = max(own margin, equity - margin held by everything else
- reserve)`, where the reserve is 20% of equity (`RISK_CROSS_RESERVE_BPS`,
default 2000, can be raised and never lowered below D2's 20%). The engine and
the paper venue call the same function, so the card's forced-close price and
the venue's cannot drift apart. It never falls below the position's own margin,
so cross is never nearer than isolated.

**Check 4 in cross.** D2's "20% spare" means 20% of equity stays free after the
order's margin. In cross there is no per-position allocation for that spare to
be spare of: the whole free balance is already backing the position, so a
forced close would consume the very money the check keeps free. Decided:

- the floor test is unchanged, so cross is never looser than isolated, and it
  still blocks with `INSUFFICIENT_FREE_MARGIN` and a sentence that says the rest
  backs all the trader's trades;
- the 20% is walled off from the forced close (the reserve above), so a cross
  forced close can take the account down to that 20% and not below it. The
  spare is real in both modes rather than a number that stops meaning anything.

**Check 3 in cross** reads the cross backing, and when it blocks it does not
suggest another leverage, because leverage does not move a cross forced close.

**What does not change.** The stop is set by the rupees risked, so contracts,
stop, "most you can lose" and the odds of being stopped are identical in both
modes (a test asserts it). Margin held for the order is identical too: cross
changes what stands behind the position, not what is set aside to open it.

**What does.** Only the forced close. It sits further away in cross, and the
money behind it is the same money behind every other trade. The trade card says
so, in rupees first: how far away, and the most a forced close could take.

## Consequences

- `orders.margin_mode` and `positions.margin_mode` (migration 0029), default
  isolated, so every existing row reads as what it always was.
- A cross trade's forced close moves as the account moves (balance, other
  trades' margin). The venue recomputes it at each test; the card shows the
  value at build time.
- On a small account with several open trades there is little free balance
  beyond the trade's own margin, so cross and isolated can be the same number.
  That is the maths, not a bug.
- Cross positions do not borrow each other's margin: each excludes every other
  position's margin from its backing. Conservative; two cross trades do not
  double-count the same money.
- Not confirmed against a recorded forced close (nor is the isolated formula;
  the fidelity report already lists it). Unrealised profit on other positions
  is counted in equity, which a real venue may not do for cross.
