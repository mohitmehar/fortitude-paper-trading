"""Every sentence the trade routes write. Rule 9: none names the price source.

Numbers inside a sentence are formatted from values code computed; the model
writes none of this (rule 3). The scan in ``tests/test_trade_routes.py`` covers
every constant here.
"""

from __future__ import annotations

from typing import Final

GAP_WARNING: Final = "Could be more if the price jumps past your stop while the US market is shut."
SAFETY_LINE_LONG: Final = (
    "A forced close would hit {forced}% below entry; your stop is {stop}% below."
)
SAFETY_LINE_SHORT: Final = (
    "A forced close would hit {forced}% above entry; your stop is {stop}% above."
)
SAME_IN_BOTH_MODES: Final = (
    "Your stop, the rupees you can lose at it and the odds of being stopped are the same "
    "either way. Only the forced close moves."
)
ISOLATED_TITLE: Final = "Isolated"
ISOLATED_SUMMARY: Final = (
    "A forced close can only take the money set aside for this trade. "
    "Your other money stays out of it."
)
CROSS_TITLE: Final = "Cross"
CROSS_SUMMARY: Final = (
    "Your free balance backs this trade, so the forced close sits further away. "
    "That looks safer, but it is the same money that holds up your other trades. "
    "A forced close in cross costs your account, not just this trade."
)
WHY_MANUAL: Final = "You chose {name} {way}. Stop {stop}% from the price."
ODDS_NO_HISTORY: Final = "Not enough past data for this stop."
ODDS_OLD_HISTORY: Final = "The stored price history is too old to say how often this stop was hit."
ODDS_OK: Final = "In the last {n} days, a stop this far away was hit in {k} of {n} days."
TRADING_UNAVAILABLE: Final = "Trading is not available right now. Your stops are still in place."
PLACED: Final = "Your trade is placed with its stop."
# A resting entry has no stop yet: the bracket's stop goes on when it fills.
PLACED_RESTING: Final = "Your order is waiting at its price. Its stop goes on the moment it fills."
PLACED_STOP_PENDING: Final = "Your trade is open. Its stop is not confirmed yet: check Positions."
NOT_PLACED: Final = "This trade was not placed."

ODDS_REASONS: Final[dict[str, str]] = {
    "fewer_days_stored_than_asked": ODDS_NO_HISTORY,
    "newest_day_is_too_old": ODDS_OLD_HISTORY,
    "unusable_candle": ODDS_NO_HISTORY,
}

NEXT_OPEN_PREFIX: Final = "Shut for new trades. Next open:"
ENTRY_RESTS: Final = (
    "This order waits until the price comes to {entry}. Nothing is bought or sold before then."
)
ENTRY_FILLS_NOW: Final = (
    "The price is already there, so this fills now at the best prices on offer, "
    "never worse than {entry}."
)
LEVERAGE_ALL_BLOCKED: Final = (
    "Your stop is too far to keep a safe buffer. Move the stop closer or lower the loss."
)
NO_CANDLES: Final = "No chart history is stored for this market yet."

# --- STOP (S26, K5) ---------------------------------------------------------
#
# Rule 9 applies to every sentence here, and rule 1: what he stopped and what
# he keeps, in rupees and plain words. No venue is named.

STOP_DONE: Final = "Everything is paused. Your stops are still in place."
STOP_NOTHING_RUNNING: Final = "Nothing was running. New trades are paused all the same."
STOP_ALREADY: Final = "Everything was already paused. Nothing changed."
STOP_BY_PLATFORM: Final = "Trading is paused by Fortitude."
STOP_KEEPS_STOPS: Final = (
    "{n} open {trades} {verb} {poss} stops. STOP does not sell anything: "
    "closing is a separate choice, and it shows you the result first."
)
RESUMED_USER: Final = "You can place trades again."
RESUMED_OWNER: Final = "Back on. The rest stay paused until you turn them on one at a time."
NOT_HALTED: Final = "That is not one of the things this STOP paused."

CLOSE_ALL_MOVED: Final = "Prices moved. Check the new result."
CLOSE_ALL_NOTHING: Final = "You have no open trades to close."
CLOSE_ALL_STALE_PRICE: Final = (
    "Prices are too old to close at right now. Nothing was closed. Try again shortly."
)
CLOSE_ALL_NO_BOOK: Final = (
    "There is not enough on offer to close everything right now. Nothing was closed."
)
CLOSE_ALL_CONFIRM: Final = "Closing everything now would give you {result}."
CLOSE_ALL_DONE: Final = "Closed {n} {trades}. Result: {result}."

# --- one position's exits (S25, O6) -------------------------------------------
#
# Rule 1: the close is said in rupees before anything else. Rule 11: an old
# price is said, and never stops him closing.

CLOSE_ONE_PREVIEW: Final = "Closing now would give you {result}."
CLOSE_ONE_STALE: Final = (
    "The price is {age} seconds old, so the result may be different. You can still close."
)
CLOSE_ONE_NO_PRICE: Final = (
    "There is no up-to-date price to work the result out from. You can still close."
)
CLOSE_ONE_NO_BOOK: Final = (
    "There is not enough on offer right now to say what closing would give. "
    "You can still close; it fills at the best prices there are."
)
CLOSE_ONE_DONE: Final = "Closed. Result: {result}."
CLOSE_ONE_PART: Final = (
    "Part closed. Result so far: {result}. The rest is still open, with its stop."
)
STOP_MOVED: Final = "Stop moved. If it fills at its price, this trade ends at {result}."
STOP_MOVED_NO_FIGURE: Final = "Stop moved."
STOP_WIDENED: Final = (
    "Stop moved further from the price. If it fills at its price, this trade ends at "
    "{result}, against {before} before."
)
STOP_UNCHANGED: Final = "That is already your stop. Nothing changed."
ENTRY_CANCELLED: Final = "Cancelled. Nothing was bought or sold."
ENTRY_REST_CANCELLED: Final = (
    "The rest is cancelled. The part that filled stays open, with its stop."
)
