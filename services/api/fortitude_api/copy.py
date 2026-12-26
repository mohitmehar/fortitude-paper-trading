"""Every sentence a trader or the admin can read from this module.

One file, so rule 9 (never name the price source in user-facing copy) is one
test: ``tests/test_copy.py`` scans every string here, and the email templates,
for the forbidden words. Paper only: nothing here mentions a broker account,
a key, KYC or depositing money.
"""

from __future__ import annotations

from typing import Final

REQUEST_RECEIVED: Final = "We have your request. We will email you."
# The open beta (ADR 0011): approved on the spot; the code is the shared passcode.
OPEN_BETA_IN: Final = "You're in. Sign in with the beta code you were given."
INVITE_EXPIRED: Final = "This invite has expired. Ask for a new one."
CODE_SENT: Final = "If these details match an account, a code is on its way."
CODE_BAD: Final = "That code did not work. Ask for a new code."
CODE_EXPIRED_RESENT: Final = "That code expired. We sent a new one."
CODE_TOO_MANY_TRIES: Final = "Too many tries. Ask for a new code."
CHECK_DETAILS: Final = "Check your details."
CONTACT_IN_USE: Final = (
    "That mobile number is already in use. Use your own number, or sign in with the email "
    "you first used."
)
SEND_FAILED: Final = "We could not send the code. Try again shortly."
PHONE_UNAVAILABLE: Final = "Try the email code instead."
NOT_ALLOWED: Final = "You do not have access to this."
SIGN_IN_FIRST: Final = "Sign in to continue."
REAL_MONEY: Final = "Fortitude is paper trading only: no real money."
TERMS_UPDATED: Final = "We updated the terms."
DECIDE_REASSURANCE: Final = (
    "Don't worry, you can change this later. For now, let's get you started."
)
RULE_ONLY_TIGHTER: Final = "This can only be tightened."
ALERTS_ARE_ON: Final = "Alerts are on."
IOS_TOO_OLD: Final = "Update iOS to 16.4 or later to get alerts on this phone."
IOS_INSTALL_FIRST: Final = (
    "Add Fortitude to your Home Screen, then open it from there to turn on alerts."
)
ALERTS_DENIED: Final = "Alerts are off. Change this in your phone settings."
PUSH_BANNER: Final = "Turn on alerts to approve trades on your phone"
PUSH_REFUSED_ENDPOINT: Final = "That device could not be added for alerts."
PUSH_DEVICE_TAKEN: Final = "That device is already linked to another account."
NOTICE_TEXT: Final = (
    "Fortitude is a paper trading platform in beta. Trades are simulated on live prices "
    "and order books, with virtual rupees. No real money is used."
)
NO_ACCOUNT: Final = "Finish the first steps to open your paper account."
BAD_AMOUNT: Final = "Pick an amount from Rs 10,000 to Rs 10,00,000, in steps of Rs 1,000."
RESET_CONFIRM: Final = "Resetting restores your paper account to the amount you chose."
RESET_STALE: Final = "Prices are {seconds} seconds old. Try again shortly."
RESET_PAUSED: Final = "Resets are paused right now. Try again shortly."
QUIET_BAD: Final = "Pick times on the hour or half hour."
DECLINED_NO_EMAIL: Final = "Declined. No email is sent."
RATE_LIMITED: Final = "Too many tries. Try again in {minutes} minutes."
CODES_RATE_LIMITED: Final = "Too many codes. Try again in {minutes} minutes."
TERMS_PARAGRAPHS: Final = (
    "Fortitude is for paper trading only. It never holds your money.",
    "Fortitude is not a broker and not an adviser.",
    "The most you can lose on a trade is the amount at your stop. It is a plan, "
    "not a guarantee, and the price can jump past a stop.",
    "We use your data to run your account and improve Fortitude. We do not sell it.",
)

INVITE_SUBJECT: Final = "Your Fortitude invite"
INVITE_BODY: Final = (
    "You are in. Open this link within {hours} hours to start paper trading with "
    "virtual rupees:\n\n{link}\n\nThe link works once. If you did not ask for this, "
    "ignore this email."
)
CODE_SUBJECT: Final = "Your Fortitude sign-in code"
CODE_BODY: Final = (
    "Your sign-in code is {code}. It works once and expires in {minutes} minutes.\n\n"
    "If you did not ask for it, ignore this email."
)
CODE_SMS: Final = "Fortitude code {code}. Valid {minutes} min. Do not share it."

# --- Module 6: reporting, alerts, admin -------------------------------------
# Every template a trader or the admin reads is here so the copy scan covers it.
# Fixed templates; the numbers are filled by code; no direction, no tips.
NOT_FOUND: Final = "We could not find that."
WHY_CAUSE_MISSING: Final = "Cause not recorded"
WHY_OPEN_PROTECTED: Final = "Open, protected"
WHY_OPEN_UNPROTECTED: Final = "Open, no stop in place yet"
WHY_CAUSE_TAP: Final = "You placed this with a tap."
WHY_CAUSE_MANDATE: Final = "This went out under a mandate you signed."
WHY_CAUSE_RULE: Final = "One of your rules placed this."
WHY_CAUSE_STRATEGY: Final = "A strategy you switched on placed this."
WHY_CAUSE_RUN_AUTOMATIC: Final = (
    "Your {noun} {name} placed this by itself, as you allowed when you switched it on."
)
WHY_CAUSE_RUN_ASKED: Final = "Your {noun} {name} suggested this and you approved it."
WHY_CAUSE_RUN_CLOSED: Final = "Your {noun} {name} closed this at {time}: its exit rule was met."
WHY_CAUSE_EXIT_RULE: Final = "Its own exit rule closed this at {time}."
WHY_CLOSE_BY_RULE: Final = "Exits never wait for an approval."
WHY_CAUSE_AGENT: Final = "Your thesis agent proposed this and you approved it."
WHY_CAUSE_STOP_BUTTON: Final = "Closed by STOP at {time}."
WHY_CAUSE_FORCED: Final = "Closed by the system at {time} to protect your account."
WHY_CAUSE_CLOSE_TAP: Final = "You closed this yourself at {time}."
WHY_CAUSE_CLOSE_ALL: Final = "Closed with Close everything at {time}."
WHY_CLOSE_NO_CARD: Final = "A close needs no card: it ends a trade you already had."
WHY_CLOSE_NO_APPROVAL: Final = "You closed it yourself, so there was nothing to approve."
WHY_STOP_MOVED: Final = "{time}: Stop moved from {old} to {new}: at risk {before} to {after}."
WHY_STOP_MOVE_REFUSED: Final = "{time}: Stop move to {new} refused: it would have risked {after}."
WHY_FILLED_PART: Final = "Filled {filled} of {size} contracts."
WHY_HIS_WORDS: Final = "You wrote: {words}"
WHY_CARD: Final = "The card showed {side} {instrument}; the most you could lose was {loss}."
WHY_CHECK_PASSED: Final = "Check {n}: passed."
WHY_CHECK_BLOCKED: Final = "Check {n}: blocked."
WHY_RESULT: Final = "Result so far: {amount}."
WHY_RESULT_CLOSED: Final = "Final result: {amount}."
WHY_RESULT_PARTS: Final = "Price move {gross}, fees and GST {fees}, funding {funding}."
WHY_NUDGE: Final = "A nudge was shown: {name}."
ALERT_NOT_ACTION: Final = "Open Fortitude to do that. Alerts can only show you something."
ALERTS_HELD: Final = "{n} alerts held during quiet hours"
SUMMARY_PUSH_TITLE: Final = "Your day"
SUMMARY_PUSH: Final = "Today: {closed} {closed_word} closed, {net}. {tail}"
SUMMARY_OPEN_PROTECTED: Final = "{n} {word} open, protected."
SUMMARY_OPEN_UNPROTECTED: Final = "{n} {word} open, {u} without a stop."
SUMMARY_NO_OPEN: Final = "No positions open."
SUMMARY_NONE_CLOSED_BODY: Final = "No trades closed today."
SUMMARY_NOT_FOUND: Final = "There is no summary for that day."
EXPORT_TAX_NOTE: Final = (
    "Fortitude does not work out tax. These are paper trades with virtual money. "
    "The file keeps the same layout so it can be handed to an accountant."
)
EXPORT_NONE: Final = "No closed trades in this range."
EXPORT_TOO_BIG: Final = "Pick a shorter range (up to 5,000 rows)."
EXPORT_STILL_OPEN: Final = "{n} positions are still open."
EXPORT_BAD_RANGE: Final = "Pick a start date that is before the end date."
TRADING_PAUSED: Final = "Paused while we check something. Your stops are still in place."
TRADING_PAUSED_BANNER: Final = "Trading is paused by Fortitude"
TRADING_RESUMED_TITLE: Final = "Trading is back"
TRADING_RESUMED: Final = "Trading is back. Strategies and agents stay off until you switch them on."
KILL_ALREADY: Final = "Already engaged"
KILL_NOT_ENGAGED: Final = "Trading is not paused."
KILL_REASON_NEEDED: Final = "Say why you are releasing it."
ADMIN_NO_ACTIVITY: Final = "No activity yet"
BAKEOFF_NO_DATA: Final = "No data"
BAKEOFF_SMALL: Final = "n<3"
BAKEOFF_HOURS_MISSING: Final = "Hours to fix: not entered"
CLARITY_THANKS: Final = "Thanks."
CLARITY_QUESTION: Final = "Did you understand what would happen?"

# --- Trader screens: marketplace, rules, limits, agent, habit profile ---------
# Same arrangement: fixed templates, figures filled by code, no direction, no tips.
MARKET_FEW_LISTED: Final = "Only a few strategies are on offer right now."
STRATEGY_NOT_ON_OFFER: Final = "This strategy is not on offer."
STRATEGY_TOO_FEW_TRADES: Final = "Too few trades to judge."
#: A strategy the owner's beta switch listed on its backtest alone (ADR 0011). It starts
#: with the lifecycle's ``BETA_NOTE`` word for word, so the label and the note agree.
STRATEGY_BETA_UNCHECKED: Final = (
    "Backtested only, not yet quality-checked: listed on its backtest alone, without "
    "the safety check or the 14-day paper run."
)
STRATEGY_PAPER_NOTE: Final = "The 14-day forward check is not finished."
STRATEGY_NO_FIGURES: Final = "The numbers for this strategy are not ready yet."
STRATEGY_NO_SOURCE: Final = "Replicates: no source"
STRATEGY_PAST_LINE: Final = "Past results with costs included. They are not a forecast."
STRATEGY_NEWER_VERSION: Final = "A newer version is available. Open the strategy again."
SWITCH_ON_OWNED: Final = "{name} already has a trade open."
SWITCH_ON_PAUSED: Final = "Trading is paused right now. Try again shortly."
SWITCH_ON_RUNNING: Final = "You already have a strategy running on {name}."
SWITCH_ON_NO_ACCOUNT: Final = "Finish the first steps to open your paper account."
SWITCH_ON_BUDGET_HIGH: Final = "The budget is more than your free balance."
SWITCH_ON_BUDGET_LOW: Final = "Pick a budget of at least Rs 1,000."
SWITCH_ON_PER_TRADE_HIGH: Final = "The most you can risk on one trade is 2% of the budget."
SWITCH_ON_DAILY_HIGH: Final = "The daily loss limit can be at most 5% of the budget."
SWITCH_ON_AUTOMATIC_NOTE: Final = (
    "It places paper trades by itself, inside the limits you sign here. Every trade has a "
    "stop and passes the same checks."
)
SWITCH_ON_DONE: Final = "Switched on. It asks you before each trade."
SWITCH_ON_DONE_AUTOMATIC: Final = "Switched on. It places paper trades for you, inside your limits."
RUNS_NOT_OPEN: Final = "This cannot be switched on yet. We are still testing the part that trades."
RUN_NEVER_ENTERS: Final = (
    "It would buy after US trading has shut, when new trades are not taken, so it can never trade."
)
RULES_UNAVAILABLE: Final = "Rule writing is not available right now. Try again shortly."
RULES_NO_STOP: Final = "Every rule needs a stop, so this one cannot be made runnable."
RULES_EMPTY: Final = "Type a rule first."
RULES_NEVER_TRIGGERED: Final = "This rule never triggered in the period tested."
RULES_NOT_BACKTESTED: Final = "Run the backtest and safety check first."
RULES_SAVED: Final = "Saved. Next, a backtest: how it would have gone, worst first."
RULES_NO_CHANGE: Final = "No change."
RULES_NAME_TAKEN: Final = "You already have a rule with that name. Give this one another name."
RULES_NEW_VERSION: Final = (
    "Saved as a new version. The version you are running carries on until you switch to it."
)
RULES_BACKTEST_QUEUED: Final = "Testing it now. The results land on this screen."
RULES_BACKTEST_ALREADY: Final = "Already testing that version. The results land on this screen."
RULES_PAUSED: Final = "Paused. No new entries. Any stop you already have stays in place."
RUN_RESUMED: Final = "Running again. It asks you before each trade."
RUN_RESUMED_AUTOMATIC: Final = "Running again. It places paper trades for you, inside your limits."
RUN_STOPPED: Final = (
    "Switched off. No new trades. A trade it already has keeps its stop and still closes by its "
    "own exit rule."
)
RUN_STOPPED_REASON: Final = "You switched it off."
RUN_ENDED: Final = "Its time is up. Switch it on again to carry on."
RUN_NOT_FOUND: Final = "We could not find that. It may already be switched off."
RUN_NOT_RUNNING: Final = "It is not running."
RUN_ALREADY_RUNNING: Final = "It is already running."
RUN_MODE_ASK: Final = "Asks you each time"
RUN_MODE_AUTOMATIC: Final = "Places trades for you"
RUN_NEVER_CHECKED: Final = "Not checked yet. It looks each time {candle} closes."
RUN_CHECKED: Final = "Last checked {time}. It looks each time {candle} closes."
RUN_ENDED_OPEN: Final = (
    "Ended, so no new trades. Its open trade keeps its stop and still closes by its own exit rule."
)
RUN_PROBLEM: Final = "It could not be checked at {time}: {problem}"
RUNS_OFF: Final = "Not being checked right now, so it makes no trades. Stops stay in place."
RULES_PAUSE_REASON: Final = "You paused it."
RULES_NOT_RUNNING: Final = "That rule is not running."
RULES_ALREADY_RUNNING: Final = "That rule is already running."
LIMITS_TIGHTEN_ONLY: Final = (
    "You can make a limit tighter here, and it works from the next order. Loosening one is "
    "not available in the beta."
)
GUARD_COOLDOWN_NAME: Final = "Cool-off after a stop"
GUARD_COOLDOWN_TEXT: Final = "After a stop-out you wait before the same instrument can open again."
GUARD_COOLDOWN_ACTIVE: Final = "{name}: waiting until {time}."
GUARD_STOPOUTS_NAME: Final = "Stop-outs in a day"
GUARD_STOPOUTS_TEXT: Final = "After {n} stop-outs in a day, new entries wait until the next day."
GUARD_STOPOUTS_ACTIVE: Final = "{name}: {n} stop-outs today."
AGENT_CONFIRM_ONLY: Final = (
    "Every trade the agent suggests comes to you to confirm, for the whole beta. It never places "
    "one itself, however many you have confirmed, because it reads news and pages from the open "
    "internet and a convincing suggestion is not the same as a good one."
)
AGENT_CANNOT_PLACE: Final = "It cannot place an order. It writes a card; you slide it."
AGENT_CANNOT_WIDEN: Final = "It cannot change these limits. Only you can, in the app."
AGENT_CANNOT_OBEY: Final = "It cannot take instructions from a news item, a page or a message."
AGENT_NEXT_EVENT: Final = "Next event in your list: {title}, {when}."
AGENT_NO_EVENT: Final = "No event in your list is coming up."
AGENT_NOTHING: Final = "Nothing to suggest for this one."
AGENT_NO_ACTIVITY: Final = "The agent has not done anything yet."
AGENT_CHECKS: Final = "{n} checks, no action"
AGENT_CHECK: Final = "1 check, no action"
AGENT_PROPOSED: Final = "Suggested: {side} {instrument}. Open the card to look."
AGENT_REJECTED_GENERIC: Final = "Blocked by your limits."
AGENT_PLACED: Final = "A trade you confirmed was placed."
AGENT_BAD_INSTRUMENT: Final = "Pick instruments from the list."
AGENT_BAD_EVENT: Final = "Pick events from the list."
AGENT_NEEDS_CHOICE: Final = "Pick at least one event and one instrument."
AGENT_REFUSED_MODE: Final = "Every trade the agent suggests comes to you to confirm."
AGENT_SIGNED: Final = "Signed. It runs for {days} days, and every suggestion waits for you."
HABIT_CLEARED: Final = "Cleared. Your trades are untouched."
HABIT_NOTHING: Final = "There was nothing to clear."
HABIT_CLEAR_NOTE: Final = (
    "Clearing resets the counts and the costs your nudges show. It does not touch your trades."
)

# --- Nudges (T12) -------------------------------------------------------------
NUDGE_UNKNOWN_CARD: Final = "That card could not be found. Build it again."
NUDGE_UNKNOWN_PATTERN: Final = "That nudge is not one this app shows."
NUDGE_WENT_AHEAD: Final = "Noted. The card is yours to confirm."
NUDGE_HELD: Final = "Held until {until}. It comes back as a fresh card with fresh figures."
NUDGE_CANCELLED: Final = "Cancelled. Nothing was placed."
NUDGE_HOLD_REFUSAL: Final = (
    "You chose to wait on this trade. It can go ahead after {until}, as a fresh card."
)
NUDGE_FEWER_ON: Final = "You will see this one less: only when your own trades show its cost."
NUDGE_FEWER_OFF: Final = "You will see this one whenever it matches."


def all_user_facing() -> list[str]:
    """Every string above, for the copy scan."""
    return [v for k, v in globals().items() if k.isupper() and isinstance(v, str)] + [
        *TERMS_PARAGRAPHS
    ]
