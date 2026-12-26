"""One config module, loaded by every Python service (handover section 7).

It fails at **start-up** on any missing or unsafe value. A service that starts
with the wrong settings is worse than one that refuses to start, because it
looks healthy: the deploy goes green and the problem surfaces as a trade.

Two environments are tracked separately and are easy to confuse:

- ``FORTITUDE_ENV`` is where the code runs: ``local``, ``ci`` or ``prod``.
- ``DELTA_ENV`` names which of the venue's hosts we read prices from.

**Nothing here can reach live trading.** Fortitude is paper-only: there is no
key, no signer and no private endpoint, so ``DELTA_ENV`` chooses a *market-data*
host and nothing more. The ``LIVE_*`` settings and the lock that validates them
are kept deliberately - rule 2's leverage ceiling reads them, and a lock that is
already in place cannot be forgotten later - but no code path can act on them.

Each service reads only its own variables. On the box the deploy renders a
per-service env file from an allow-list, so the api is never even given
``DATABASE_URL_SYSTEM`` — and ``required_secrets`` here is the same idea
expressed as a start-up check, so a misrendered env file fails loudly.
"""

from __future__ import annotations

import json
import os
import re
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Final, Literal
from urllib.parse import urlparse

__all__ = [
    "ConfigError",
    "MarketDataFeed",
    "Service",
    "Settings",
    "dotenv_into_environ",
    "load_settings",
    "read_dotenv",
]

Service = Literal["api", "engine", "agent", "worker", "notifier"]
FortitudeEnv = Literal["local", "ci", "prod"]
DeltaEnv = Literal["testnet", "live"]
MarketDataFeed = Literal["delta", "fake", "recorded"]

SERVICES: Final[tuple[Service, ...]] = (
    "api",
    "engine",
    "agent",
    "worker",
    "notifier",
)
# Typed tuples rather than bare literals, so that `value not in TUPLE` narrows
# the string to its Literal type and these assignments need no `type: ignore`.
FORTITUDE_ENVS: Final[tuple[FortitudeEnv, ...]] = ("local", "ci", "prod")
DELTA_ENVS: Final[tuple[DeltaEnv, ...]] = ("testnet", "live")
MARKET_DATA_FEEDS: Final[tuple[MarketDataFeed, ...]] = ("delta", "fake", "recorded")
#: Which public host the market-data adapter reads. Empty follows ``DELTA_ENV``.
MARKET_DATA_HOSTS: Final[tuple[str, ...]] = ("", "testnet", "production")
#: The ``fx_rates.source`` CHECK, mirrored here so a typo fails at start-up
#: rather than at the one insert sizing is waiting on.
#: `fixed_config` is a constant typed into config, not a rate anybody fetched.
#: It exists because the other two cannot write a row: the venue lists no
#: USD/INR product (checked live, 12 Nov 2026) and `reference_daily` has no
#: fetcher. Sizing therefore blocked on the first card, not on a stale rate.
#: The owner chose to run the beta on a constant; see migration 0029.
FX_SOURCES: Final[tuple[str, ...]] = ("venue_public", "reference_daily", "fixed_config")

# Which database role each service connects as (handover 5.1). This is a trust
# boundary, not a convenience: TB2 says the api never connects as
# `fortitude_system`.
_DATABASE_VAR: Final[dict[str, str]] = {
    "api": "DATABASE_URL_APP",
    "engine": "DATABASE_URL_SYSTEM",
    "worker": "DATABASE_URL_SYSTEM",
    "notifier": "DATABASE_URL_SYSTEM",
    "agent": "DATABASE_URL_AGENT",
}

# The `[secret]` variables each service cannot run without.
_REQUIRED_SECRETS: Final[dict[str, tuple[str, ...]]] = {
    "api": ("DATABASE_URL_APP", "OTP_PEPPER"),
    "engine": ("DATABASE_URL_SYSTEM",),
    "agent": ("DATABASE_URL_AGENT",),
    "worker": ("DATABASE_URL_SYSTEM",),
    "notifier": ("DATABASE_URL_SYSTEM",),
}

# Tighten-only ceilings and floors (K1, K2). A config may be stricter than the
# signed default and never looser.
MAX_LEVERAGE_CEILING: Final = Decimal("5")
LIQ_STOP_MULTIPLE_FLOOR: Final = Decimal("3")
CROSS_RESERVE_BPS_FLOOR: Final = 2000
COOLDOWN_MINUTES_FLOOR: Final = 30
STOPOUTS_PER_DAY_CEILING: Final = 2


class ConfigError(RuntimeError):
    """A setting is missing or unsafe. Raised at start-up, never later."""


def _get(env: dict[str, str], name: str, default: str = "") -> str:
    return env.get(name, default).strip()


def _get_int(env: dict[str, str], name: str, default: int) -> int:
    raw = _get(env, name)
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError as error:
        raise ConfigError(f"{name} must be a whole number, got {raw!r}") from error


def _get_decimal(env: dict[str, str], name: str, default: str) -> Decimal:
    """Decimal, never float: these feed the sizing calculation (R10)."""
    raw = _get(env, name) or default
    try:
        value = Decimal(raw)
    except InvalidOperation as error:
        raise ConfigError(f"{name} must be a decimal, got {raw!r}") from error
    if not value.is_finite():
        raise ConfigError(f"{name} must be finite, got {raw!r}")
    return value


def _get_bool(env: dict[str, str], name: str, default: bool = False) -> bool:
    raw = _get(env, name).lower()
    if not raw:
        return default
    if raw in {"1", "true", "yes", "on"}:
        return True
    if raw in {"0", "false", "no", "off"}:
        return False
    raise ConfigError(f"{name} must be true or false, got {raw!r}")


def _get_list(env: dict[str, str], name: str) -> list[str]:
    return [part.strip() for part in _get(env, name).split(",") if part.strip()]


def _get_weights(env: dict[str, str], name: str) -> dict[str, int]:
    """``{"endpoint": weight}`` from JSON, for the venue's request budget.

    Empty is valid and is the common case: every endpoint then costs
    ``DEFAULT_WEIGHT``, which spec 01 sets at 10 because "a guess that is too
    high is safe". A malformed value is not valid - a budget nobody can parse
    is a budget nobody is keeping, and the first sign of it would be the venue
    rate-limiting the price feed.
    """
    raw = _get(env, name)
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
    except ValueError as error:
        raise ConfigError(f"{name} must be JSON, got {raw!r}") from error
    if not isinstance(parsed, dict):
        raise ConfigError(f"{name} must be a JSON object of endpoint -> weight, got {raw!r}")

    weights: dict[str, int] = {}
    for key, value in parsed.items():
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise ConfigError(f"{name}[{key!r}] must be a whole number of weight, got {value!r}")
        weights[str(key)] = value
    return weights


class Settings:
    """Validated settings. Construct through ``load_settings``."""

    def __init__(self, env: dict[str, str]) -> None:
        self._env = env

        # ---- core -------------------------------------------------------
        fortitude_env = _get(env, "FORTITUDE_ENV", "local")
        if fortitude_env not in FORTITUDE_ENVS:
            raise ConfigError(f"FORTITUDE_ENV must be local, ci or prod, got {fortitude_env!r}")
        self.fortitude_env: FortitudeEnv = fortitude_env

        service = _get(env, "SERVICE_NAME", "api")
        if service not in SERVICES:
            raise ConfigError(f"SERVICE_NAME must be one of {', '.join(SERVICES)}, got {service!r}")
        self.service_name: Service = service

        self.log_level = _get(env, "LOG_LEVEL", "INFO").upper()
        self.log_format = _get(env, "LOG_FORMAT", "json")
        self.git_sha = _get(env, "GIT_SHA", "unknown")
        self.display_tz = _get(env, "DISPLAY_TZ", "Asia/Kolkata")
        self.app_origin = _get(env, "APP_ORIGIN", "http://localhost:3000")
        self.api_origin = _get(env, "API_ORIGIN", "http://localhost:8000")
        self.egress_ip = _get(env, "FORTITUDE_EGRESS_IP")

        # ---- database ---------------------------------------------------
        self.database_url_migrator = _get(env, "DATABASE_URL_MIGRATOR")
        self.database_url_app = _get(env, "DATABASE_URL_APP")
        self.database_url_admin = _get(env, "DATABASE_URL_ADMIN")
        self.database_url_system = _get(env, "DATABASE_URL_SYSTEM")
        self.database_url_agent = _get(env, "DATABASE_URL_AGENT")

        # ---- auth -------------------------------------------------------
        self.session_cookie_name = _get(env, "SESSION_COOKIE_NAME", "ftd_session")
        self.session_cookie_domain = _get(env, "SESSION_COOKIE_DOMAIN", "localhost")
        self.session_ttl_days = _get_int(env, "SESSION_TTL_DAYS", 30)
        self.otp_pepper = _get(env, "OTP_PEPPER")

        # ---- Delta ------------------------------------------------------
        delta_env = _get(env, "DELTA_ENV", "testnet")
        if delta_env not in DELTA_ENVS:
            raise ConfigError(f"DELTA_ENV must be testnet or live, got {delta_env!r}")
        self.delta_env: DeltaEnv = delta_env
        self.live_trading_enabled = _get_bool(env, "LIVE_TRADING_ENABLED")
        self.live_trading_allowed_user_ids = _get_list(env, "LIVE_TRADING_ALLOWED_USER_IDS")

        self.aws_region = _get(env, "AWS_REGION", "ap-south-1")

        # ---- market data (spec 01, O1) ----------------------------------
        #
        # The hosts. `.env.example` records both REST URLs as verified against
        # delta-exchange-mcp's config, with paths under /v2; the paths
        # themselves are not (OPEN-QUESTIONS Q23). They are read here rather
        # than in the adapter so that `fortitude_core.venues.factory` can build
        # the configured feed from settings alone - which is what lets a worker
        # or the engine get an adapter without naming a concrete class, and
        # keeps the `concrete-adapters-are-private-to-the-seam` contract whole.
        self.delta_testnet_rest_url = _get(
            env, "DELTA_TESTNET_REST_URL", "https://cdn-ind.testnet.deltaex.org"
        )
        self.delta_live_rest_url = _get(
            env, "DELTA_LIVE_REST_URL", "https://api.india.delta.exchange"
        )
        self.delta_user_agent = _get(env, "DELTA_USER_AGENT", "fortitude/0.1")
        # Assumption (spec 01 names no timeout). Long enough for a slow public
        # endpoint, short enough that a hung read surfaces as `down` inside the
        # 10 s the feed-state machine allows (FEED_DOWN_DETECT_SECONDS) rather
        # than leaving a price quietly ageing.
        self.delta_http_timeout_seconds = _get_int(env, "DELTA_HTTP_TIMEOUT_SECONDS", 8)
        self.delta_rate_weights = _get_weights(env, "DELTA_RATE_WEIGHTS_JSON")

        # Which market-data feed `fortitude_core.venues.factory` builds: the
        # venue's public REST adapter, the scriptable offline fake, or the real
        # adapter replaying a recorded fixture pack. The last two exist so the
        # ingest jobs can be run and tested end to end with no network at all -
        # CI never calls the network - and `_validate_market_data` refuses both
        # in prod, because a production feed answering from memory would invent
        # every price, stop and paper fill in the system.
        feed = _get(env, "MARKET_DATA_FEED", "delta").lower()
        if feed not in MARKET_DATA_FEEDS:
            raise ConfigError(
                f"MARKET_DATA_FEED must be one of {', '.join(MARKET_DATA_FEEDS)}, got {feed!r}"
            )
        self.market_data_feed: MarketDataFeed = feed
        # Which PUBLIC host the adapter reads, separately from DELTA_ENV. The
        # testnet host lists 17 perpetuals and lacks oil, Tesla and Apple, so
        # real history only exists on the production host; but DELTA_ENV=live
        # is also the first of the three flags that gate real-money trading,
        # which this repo never sets. This setting reads the production host
        # for data and touches nothing else: `is_live`, `_validate_live_lock`
        # and every order path look at DELTA_ENV and the two LIVE_* flags only.
        # Empty (the default) keeps the old behaviour: follow DELTA_ENV.
        host = _get(env, "MARKET_DATA_HOST", "").lower()
        if host not in MARKET_DATA_HOSTS:
            raise ConfigError(
                f"MARKET_DATA_HOST must be empty, testnet or production, got {host!r}"
            )
        self.market_data_host: str = host
        # Where the `recorded` feed replays from. Empty means the pack Module 1
        # left beside the adapter's own tests, which the factory resolves from
        # its own location rather than from the working directory.
        self.market_data_fixtures = _get(env, "MARKET_DATA_FIXTURES")

        self.delta_ws_fallback_poll_seconds = _get_int(env, "DELTA_WS_FALLBACK_POLL_SECONDS", 2)
        self.delta_rate_budget_per_5min = _get_int(env, "DELTA_RATE_BUDGET_PER_5MIN_GLOBAL", 10_000)
        self.delta_rate_shed_at_weight = _get_int(env, "DELTA_RATE_SHED_AT_WEIGHT", 8_000)
        self.delta_product_sync_interval_minutes = _get_int(
            env, "DELTA_PRODUCT_SYNC_INTERVAL_MINUTES", 60
        )
        # Assumption (spec 01): jittered reconnect backoff, 1 s to 30 s.
        self.feed_reconnect_min_seconds = _get_int(env, "FEED_RECONNECT_MIN_SECONDS", 1)
        self.feed_reconnect_max_seconds = _get_int(env, "FEED_RECONNECT_MAX_SECONDS", 30)
        self.feed_down_detect_seconds = _get_int(env, "FEED_DOWN_DETECT_SECONDS", 10)
        self.feed_down_tell_user_seconds = _get_int(env, "FEED_DOWN_TELL_USER_SECONDS", 60)
        self.price_notify_max_per_second = _get_int(env, "PRICE_NOTIFY_MAX_PER_SECOND", 4)

        # ---- recorded order books (D7) ----------------------------------
        self.orderbook_snapshot_interval_seconds = _get_int(
            env, "ORDERBOOK_SNAPSHOT_INTERVAL_SECONDS", 30
        )
        self.orderbook_snapshot_levels = _get_int(env, "ORDERBOOK_SNAPSHOT_LEVELS", 20)
        # Assumption (D7, OPEN-QUESTIONS Q10). Here rather than in the
        # migration or the sweep, because Module 2's replay harness is the only
        # consumer that can say whether 30 days is enough.
        self.orderbook_snapshot_retention_days = _get_int(
            env, "ORDERBOOK_SNAPSHOT_RETENTION_DAYS", 30
        )

        # ---- Binance history and backup feed (O1) -----------------------
        self.binance_rest_url = _get(env, "BINANCE_REST_URL", "https://api.binance.com")
        self.binance_history_days_1m = _get_int(env, "BINANCE_HISTORY_DAYS_1M", 180)
        self.binance_history_years_1d = _get_int(env, "BINANCE_HISTORY_YEARS_1D", 3)
        # Assumption (spec 01): the agreement bars for the backup feed.
        self.binance_agreement_min_correlation = _get_decimal(
            env, "BINANCE_AGREEMENT_MIN_CORRELATION", "0.95"
        )
        self.binance_agreement_max_median_gap_bps = _get_int(
            env, "BINANCE_AGREEMENT_MAX_MEDIAN_GAP_BPS", 50
        )
        self.binance_agreement_window_days = _get_int(env, "BINANCE_AGREEMENT_WINDOW_DAYS", 14)
        # Binance's USD-M futures host. A separate setting because it is a
        # separate host with a separate path: oil is listed there (CLUSDT) and
        # not on spot, which is why a search of the spot catalogue found
        # nothing (ADR 0006's correction).
        self.binance_futures_rest_url = _get(
            env, "BINANCE_FUTURES_REST_URL", "https://fapi.binance.com"
        )
        # How far back the backup daily loader reaches. Separate from
        # `binance_history_years_1d` because this one is sized by what the
        # leverage ladder asks (90 days) plus room for a gap, and loading three
        # years of a series we only count days in is work nobody reads.
        # (Assumption)
        self.binance_backup_history_days_1d = _get_int(env, "BINANCE_BACKUP_HISTORY_DAYS_1D", 400)
        # Off by default: turn on only once the source's data terms allow it.
        #
        # With this false, an instrument whose own stored history is shorter
        # than the window answers "not enough history", which is what it does
        # today. With it true, the stop-odds count may fall back to an
        # `internal` backup series, and the answer is labelled `backup` all the
        # way out to the API so a screen can say whose data it is.
        #
        # A derived count of days is arguably a statistic rather than the data,
        # but that is a legal reading and not ours to make, so the capability
        # ships built and switched off. OPEN-QUESTIONS Q27.
        self.stop_odds_allow_backup_source = _get_bool(env, "STOP_ODDS_ALLOW_BACKUP_SOURCE", False)
        # How far back the backup daily loader reaches for an instrument whose
        # backup series the strategy desk reads (gold, ADR 0009). The desk needs
        # 250 daily bars and a slow strategy needs years to reach the gate's 30
        # trades; the venue has about 240 days. Gold's deep series starts in
        # August 2020, so asking for more than it holds is harmless: the source
        # answers with what it has. (Assumption)
        self.binance_desk_history_days_1d = _get_int(env, "BINANCE_DESK_HISTORY_DAYS_1D", 2_400)
        # The owner's Q27 decision (17 Nov 2026), and OFF by default.
        #
        # On: when an instrument's own daily history is shorter than the desk's
        # floor, the desk may judge a strategy on the venue's own bars extended
        # backwards by the backup series' *returns* (never its price levels),
        # and every figure it stores says so ("Backtested on N years of history
        # from a backup source"). Off: the desk skips, as it always has. The
        # gate's thresholds are the same either way. ADR 0009.
        self.desk_allow_backup_history = _get_bool(env, "DESK_ALLOW_BACKUP_HISTORY", False)
        # Switched-on strategies and rules trade on paper (ADR 0015, D14). Off: the
        # worker judges no candle for a run and the engine acts on no signal, so a
        # run is saved and nothing more happens - as before. Turning it off again
        # also stops a strategy's own exits; stops and targets are not affected.
        self.strategy_runs_enabled = _get_bool(env, "STRATEGY_RUNS_ENABLED", False)
        # The owner's beta switch (25 Nov 2026, ADR 0011). On: the desk may list the
        # strategies named in `lab.launch.BETA_SLUGS` on their backtest alone, without
        # the robustness gate or the 14-day paper stage, each flagged "Backtested only,
        # not yet quality-checked". The gate itself is unchanged. Off by default.
        self.desk_beta_skip_gate = _get_bool(env, "DESK_BETA_SKIP_GATE", False)

        # ---- instruments and contract maths (spec 01) -------------------
        self.beta_symbols = _get_list(env, "BETA_SYMBOLS")
        # Assumption (spec 01): an instrument is listed only at or under this
        # spread, checked hourly.
        self.spread_check_max_bps = _get_int(env, "SPREAD_CHECK_MAX_BPS", 30)
        self.spread_check_interval_minutes = _get_int(env, "SPREAD_CHECK_INTERVAL_MINUTES", 60)
        # 18% GST on fees. Not an Assumption - it is the Indian rate - but it is
        # config because a rate change must not need a release.
        self.gst_on_fees_bps = _get_int(env, "GST_ON_FEES_BPS", 1_800)
        self.usd_inr_source = _get(env, "USD_INR_SOURCE", "venue_public")
        # Assumption (spec 01, "Where does the rupee rate come from with no
        # trading account?" - "the venue's public rate if its API exposes one").
        # CHECKED 2026-11-13 (Q23): the venue does NOT list USDINR - the ticker
        # answers 200 with `result: null`, and the product list holds no USD/INR
        # pair at all (only crypto/INR spot pairs such as BTC_INR). So with this
        # default the fx job always writes nothing. It is a symbol in config and
        # not a literal for that reason; the fix is an owner decision about where
        # the rate comes from, not a rename. When the
        # ticker is not there the fx job writes nothing and says so, and a rate
        # older than FX_RATE_MAX_AGE_HOURS blocks sizing (rule 11) rather than
        # a rupee figure being guessed at.
        self.fx_usdinr_venue_symbol = _get(env, "FX_USDINR_VENUE_SYMBOL", "USDINR")

        # Rupees per dollar, used only when USD_INR_SOURCE is `fixed_config`.
        # (Assumption: 90, set by the owner on 13 Nov 2026.) A constant, not a
        # measurement: it does not move when the market does, so every rupee
        # figure drifts with the real rate until somebody changes it. It is here
        # so the beta can run at all, and it is the first thing a real daily
        # source replaces.
        self.usd_inr_fixed_rate = _get_decimal(env, "USD_INR_FIXED_RATE", "90")
        # USD_INR_SOURCE=reference_daily (review R6a): the ECB's daily reference
        # rate, read through Frankfurter (keyless). With it the constant above
        # is only the fallback, written when no reference rate younger than
        # FX_RATE_MAX_AGE_HOURS is stored. Host and path are config so a move
        # of the service is an env change, not a release.
        self.fx_reference_base_url = _get(
            env, "FX_REFERENCE_BASE_URL", "https://api.frankfurter.dev"
        )
        self.fx_reference_path = _get(env, "FX_REFERENCE_PATH", "/v1/latest")
        # Assumption (review R6a): a reference rate outside this band is a bad
        # answer, not a market move, and is not written. INR has traded 60-100
        # to the dollar for fifteen years.
        self.fx_reference_min_rate = _get_decimal(env, "FX_REFERENCE_MIN_RATE", "60")
        self.fx_reference_max_rate = _get_decimal(env, "FX_REFERENCE_MAX_RATE", "150")
        # Assumption. How far back the ingest jobs reach when the caller does
        # not say: 500 bars covers the warm-up of every indicator in
        # `packages/indicators-py`, and three days of funding covers a weekend
        # plus one missed run.
        self.candle_backfill_bars = _get_int(env, "CANDLE_BACKFILL_BARS", 500)
        self.funding_backfill_hours = _get_int(env, "FUNDING_BACKFILL_HOURS", 72)
        # Assumption (spec 01): a rupee rate older than this blocks sizing
        # rather than being used anyway.
        self.fx_rate_max_age_hours = _get_int(env, "FX_RATE_MAX_AGE_HOURS", 48)
        self.market_hours_exchange_tz = _get(env, "MARKET_HOURS_EXCHANGE_TZ", "America/New_York")

        # ---- the model gateway (H1, H4, D4) -----------------------------
        self.anthropic_api_key = _get(env, "ANTHROPIC_API_KEY")
        self.anthropic_model_large = _get(env, "ANTHROPIC_MODEL_LARGE")
        self.anthropic_model_small = _get(env, "ANTHROPIC_MODEL_SMALL")
        self.ai_model_routes_path = _get(
            env,
            "AI_MODEL_ROUTES_PATH",
            "packages/core-py/fortitude_core/model_gateway/routes.json",
        )
        # D4. Rs 50 a day per user (Assumption), Rs 25 of it reserved for the
        # thesis agent, and Rs 100 a week as the bake-off bar. All in paise,
        # because rupees are integer paise everywhere.
        self.ai_daily_cost_cap_paise = _get_int(env, "AI_DAILY_COST_CAP_PAISE", 5_000)
        self.ai_agent_daily_reserve_paise = _get_int(env, "AI_AGENT_DAILY_RESERVE_PAISE", 2_500)
        self.ai_weekly_budget_target_paise = _get_int(env, "AI_WEEKLY_BUDGET_TARGET_PAISE", 10_000)
        self.ai_cost_fx_paise_per_usd = _get_int(env, "AI_COST_FX_PAISE_PER_USD", 8_800)
        self.ai_timeout_seconds = _get_int(env, "AI_TIMEOUT_SECONDS", 30)
        self.ai_max_retries = _get_int(env, "AI_MAX_RETRIES", 1)

        # ---- risk defaults (K1, K2) -------------------------------------
        self.risk_per_trade_bps = _get_int(env, "RISK_PER_TRADE_BPS", 200)
        self.risk_daily_loss_bps = _get_int(env, "RISK_DAILY_LOSS_BPS", 500)
        self.risk_total_loss_bps = _get_int(env, "RISK_TOTAL_LOSS_BPS", 1500)
        self.risk_account_daily_loss_bps = _get_int(env, "RISK_ACCOUNT_DAILY_LOSS_BPS", 800)
        self.risk_max_leverage = _get_decimal(env, "RISK_MAX_LEVERAGE", "5")
        self.risk_liq_stop_multiple = _get_decimal(env, "RISK_LIQ_STOP_MULTIPLE", "3")
        # Assumption (margin mode): the share of equity a cross trade's forced
        # close is not allowed to reach. D2's 20% spare, walled off. Can be
        # raised, never lowered below D2's own 20%.
        self.risk_cross_reserve_bps = _get_int(env, "RISK_CROSS_RESERVE_BPS", 2000)
        self.risk_max_open_positions = _get_int(env, "RISK_MAX_OPEN_POSITIONS", 3)
        self.risk_max_trades_per_day = _get_int(env, "RISK_MAX_TRADES_PER_DAY", 5)
        self.guard_cooldown_minutes = _get_int(env, "GUARD_COOLDOWN_MINUTES", 30)
        self.guard_max_stopouts_per_day = _get_int(env, "GUARD_MAX_STOPOUTS_PER_DAY", 2)
        self.stale_price_mark_seconds = _get_int(env, "STALE_PRICE_MARK_SECONDS", 10)
        self.stale_price_block_seconds = _get_int(env, "STALE_PRICE_BLOCK_SECONDS", 30)

        self._validate()

    # -----------------------------------------------------------------
    @property
    def is_prod(self) -> bool:
        return self.fortitude_env == "prod"

    @property
    def is_live(self) -> bool:
        """All three, or it is not live (R16).

        Used wherever code asks "is real money at stake?", so that the answer
        can never be yes because one flag was set by accident.
        """
        return (
            self.delta_env == "live"
            and self.live_trading_enabled
            and bool(self.live_trading_allowed_user_ids)
        )

    @property
    def delta_rest_url(self) -> str:
        """The public REST host for the venue environment this service reads.

        One property rather than a choice at each call site: ``DELTA_ENV``
        decides which host, and a caller that picked for itself could read
        testnet prices while the rest of the process believed it was live.
        """
        return self.delta_live_rest_url if self.delta_env == "live" else self.delta_testnet_rest_url

    @property
    def market_data_env(self) -> DeltaEnv:
        """The venue environment the market data is read from: ``instruments.env``.

        ``MARKET_DATA_HOST=production`` reads the production host and says so
        (``live``), because a row of production specs labelled ``testnet`` would
        be a lie in the one column that records where specs came from. Never
        used to decide whether trading is allowed; that is ``is_live``.
        """
        if self.market_data_host == "production":
            return "live"
        if self.market_data_host == "testnet":
            return "testnet"
        return self.delta_env

    @property
    def market_data_rest_url(self) -> str:
        """The public REST host the market-data adapter reads. Data only."""
        if self.market_data_env == "live":
            return self.delta_live_rest_url
        return self.delta_testnet_rest_url

    def database_url(self) -> str:
        """The one URL this service may use.

        Not a choice the caller gets to make: the role is the trust boundary.
        """
        return self._env.get(_DATABASE_VAR[self.service_name], "").strip()

    # -----------------------------------------------------------------
    def _validate(self) -> None:
        self._validate_live_lock()
        self._validate_origins()
        self._validate_risk_limits()
        self._validate_market_data()
        self._validate_ai_budget()
        self._validate_required_secrets()

    def _validate_market_data(self) -> None:
        """The numbers that would silently produce a wrong rupee figure.

        Each of these has a failure mode that does not look like a failure: a
        zero FX age limit blocks every trade, a negative one accepts a rate from
        last year, and a snapshot retention of zero deletes the books Module 2
        replays. A start-up error is the cheapest place to find out.
        """
        for name, value in (
            ("SPREAD_CHECK_MAX_BPS", self.spread_check_max_bps),
            ("GST_ON_FEES_BPS", self.gst_on_fees_bps),
            ("FX_RATE_MAX_AGE_HOURS", self.fx_rate_max_age_hours),
            ("ORDERBOOK_SNAPSHOT_INTERVAL_SECONDS", self.orderbook_snapshot_interval_seconds),
            ("ORDERBOOK_SNAPSHOT_LEVELS", self.orderbook_snapshot_levels),
            ("ORDERBOOK_SNAPSHOT_RETENTION_DAYS", self.orderbook_snapshot_retention_days),
            ("DELTA_RATE_BUDGET_PER_5MIN_GLOBAL", self.delta_rate_budget_per_5min),
        ):
            if value <= 0:
                raise ConfigError(f"{name} must be positive, got {value}")

        # Shedding at or above the budget is shedding that never happens, and
        # the first sign of it would be the venue rate-limiting the feed.
        if self.delta_rate_shed_at_weight >= self.delta_rate_budget_per_5min:
            raise ConfigError(
                f"DELTA_RATE_SHED_AT_WEIGHT={self.delta_rate_shed_at_weight} is not "
                f"below DELTA_RATE_BUDGET_PER_5MIN_GLOBAL="
                f"{self.delta_rate_budget_per_5min}. Shedding has to start before "
                "the budget runs out, or it never starts."
            )

        if self.stale_price_block_seconds <= self.stale_price_mark_seconds:
            raise ConfigError(
                f"STALE_PRICE_BLOCK_SECONDS={self.stale_price_block_seconds} must be "
                f"above STALE_PRICE_MARK_SECONDS={self.stale_price_mark_seconds}, or "
                "a price is blocked before it is ever shown as stale and the "
                "trader is never told why."
            )

        if self.feed_reconnect_min_seconds > self.feed_reconnect_max_seconds:
            raise ConfigError(
                "FEED_RECONNECT_MIN_SECONDS is above FEED_RECONNECT_MAX_SECONDS; "
                "the jittered backoff range would be empty."
            )

        for name, value in (
            ("DELTA_HTTP_TIMEOUT_SECONDS", self.delta_http_timeout_seconds),
            ("CANDLE_BACKFILL_BARS", self.candle_backfill_bars),
            ("FUNDING_BACKFILL_HOURS", self.funding_backfill_hours),
        ):
            if value <= 0:
                raise ConfigError(f"{name} must be positive, got {value}")

        if self.usd_inr_source == "fixed_config" and self.usd_inr_fixed_rate <= 0:
            raise ConfigError(
                f"USD_INR_SOURCE=fixed_config needs a positive USD_INR_FIXED_RATE, got "
                f"{self.usd_inr_fixed_rate}. This number multiplies into every rupee "
                "figure the trader acts on, so a zero or a minus is not a number to "
                "fail quietly on."
            )

        if self.usd_inr_source not in FX_SOURCES:
            raise ConfigError(
                f"USD_INR_SOURCE must be one of {', '.join(FX_SOURCES)}, got "
                f"{self.usd_inr_source!r}. It is written into every `fx_rates` row "
                "and the column has a CHECK, so a typo here is a failed insert at "
                "the one moment sizing is waiting for a rate."
            )

        # A feed that answers from memory must never be reachable in prod. Not a
        # style preference: every rupee figure, every stop and every paper fill
        # is priced from this.
        if self.market_data_feed != "delta" and self.is_prod:
            raise ConfigError(
                f"MARKET_DATA_FEED={self.market_data_feed} in prod. Both offline "
                "feeds answer from memory or from a recorded pack, so every "
                "price, stop and paper fill would be invented. Only `delta` "
                "reads the venue."
            )

        if self.market_data_feed == "delta":
            host = self.market_data_rest_url
            if not host:
                raise ConfigError(
                    f"DELTA_{self.market_data_env.upper()}_REST_URL is empty, so the "
                    "market-data adapter has nowhere to read prices from."
                )
            if urlparse(host).scheme != "https":
                raise ConfigError(
                    f"the {self.market_data_env} REST URL must be https, got {host!r}. "
                    "Prices decide every stop in the product; they do not travel "
                    "in clear."
                )

    def _validate_ai_budget(self) -> None:
        """D4: the cap, the agent's reserve inside it, and the weekly target."""
        for name, value in (
            ("AI_DAILY_COST_CAP_PAISE", self.ai_daily_cost_cap_paise),
            ("AI_WEEKLY_BUDGET_TARGET_PAISE", self.ai_weekly_budget_target_paise),
            ("AI_COST_FX_PAISE_PER_USD", self.ai_cost_fx_paise_per_usd),
            ("AI_TIMEOUT_SECONDS", self.ai_timeout_seconds),
        ):
            if value <= 0:
                raise ConfigError(f"{name} must be positive, got {value}")

        if self.ai_agent_daily_reserve_paise < 0:
            raise ConfigError(
                f"AI_AGENT_DAILY_RESERVE_PAISE must not be negative, got "
                f"{self.ai_agent_daily_reserve_paise}"
            )

        # D4 says the agent's reserve sits *within* the cap. A reserve larger
        # than the cap would starve explanations the moment the agent ran, which
        # is the opposite of what the reserve is for.
        if self.ai_agent_daily_reserve_paise > self.ai_daily_cost_cap_paise:
            raise ConfigError(
                f"AI_AGENT_DAILY_RESERVE_PAISE={self.ai_agent_daily_reserve_paise} is "
                f"above AI_DAILY_COST_CAP_PAISE={self.ai_daily_cost_cap_paise}. D4 puts "
                "the thesis agent's reserve inside the daily cap, not beside it."
            )

    def _validate_live_lock(self) -> None:
        """Live needs all three settings, and only the founder sets them.

        Kept after the paper-trading pivot even though nothing can reach a live
        venue any more. It costs one method, it is the thing a future live
        build would otherwise have to remember to add back, and
        ``risk_max_leverage`` is validated beside it.
        """
        if self.delta_env != "live":
            return
        if not self.live_trading_enabled:
            raise ConfigError(
                "DELTA_ENV=live without LIVE_TRADING_ENABLED=true. Live trading "
                "needs all three live settings; only the founder sets them."
            )
        if not self.live_trading_allowed_user_ids:
            raise ConfigError(
                "DELTA_ENV=live with an empty LIVE_TRADING_ALLOWED_USER_IDS. "
                "Live trading is per user, by explicit allow-list."
            )

    def _validate_origins(self) -> None:
        if not self.is_prod:
            return

        app = urlparse(self.app_origin)
        if app.scheme != "https":
            raise ConfigError(f"APP_ORIGIN must be https in prod, got {self.app_origin!r}")

        host = app.hostname or ""
        domain = self.session_cookie_domain
        # TB1: the cookie is set on the parent domain so app.<domain> and
        # api.<domain> share it. A mismatch does not error at runtime - sign-in
        # just silently never sticks - so it is caught here.
        matches = host == domain or (domain.startswith(".") and host.endswith(domain[1:]))
        if not matches:
            raise ConfigError(
                f"SESSION_COOKIE_DOMAIN={domain!r} does not cover APP_ORIGIN host "
                f"{host!r}. The session cookie would never be sent, and sign-in "
                "would fail silently."
            )

    def _validate_risk_limits(self) -> None:
        """K1, K2: a config may tighten a signed limit, never loosen it."""
        if self.risk_max_leverage > MAX_LEVERAGE_CEILING:
            raise ConfigError(
                f"RISK_MAX_LEVERAGE={self.risk_max_leverage} is above the "
                f"{MAX_LEVERAGE_CEILING}x cap (R6). Limits can be tightened, not loosened."
            )
        if self.risk_max_leverage <= 0:
            raise ConfigError(f"RISK_MAX_LEVERAGE must be positive, got {self.risk_max_leverage}")
        if self.risk_liq_stop_multiple < LIQ_STOP_MULTIPLE_FLOOR:
            raise ConfigError(
                f"RISK_LIQ_STOP_MULTIPLE={self.risk_liq_stop_multiple} is below "
                f"{LIQ_STOP_MULTIPLE_FLOOR}. The forced-close price must stay at "
                "least 3x the stop distance away."
            )
        if self.risk_cross_reserve_bps < CROSS_RESERVE_BPS_FLOOR:
            raise ConfigError(
                f"RISK_CROSS_RESERVE_BPS={self.risk_cross_reserve_bps} is below "
                f"{CROSS_RESERVE_BPS_FLOOR}. D2 keeps 20% of equity free; in cross mode "
                "that reserve is also kept out of the forced close, and can only grow."
            )
        if self.guard_cooldown_minutes < COOLDOWN_MINUTES_FLOOR:
            raise ConfigError(
                f"GUARD_COOLDOWN_MINUTES={self.guard_cooldown_minutes} is below "
                f"{COOLDOWN_MINUTES_FLOOR}. The revenge-trade guard can be "
                "tightened, not loosened (K2)."
            )
        if self.guard_max_stopouts_per_day > STOPOUTS_PER_DAY_CEILING:
            raise ConfigError(
                f"GUARD_MAX_STOPOUTS_PER_DAY={self.guard_max_stopouts_per_day} is "
                f"above {STOPOUTS_PER_DAY_CEILING}. Tighten-only (K2)."
            )
        for name, value in (
            ("RISK_MAX_OPEN_POSITIONS", self.risk_max_open_positions),
            ("RISK_MAX_TRADES_PER_DAY", self.risk_max_trades_per_day),
            ("STALE_PRICE_BLOCK_SECONDS", self.stale_price_block_seconds),
        ):
            if value <= 0:
                raise ConfigError(f"{name} must be positive, got {value}")

    def _validate_required_secrets(self) -> None:
        missing = [
            name
            for name in _REQUIRED_SECRETS[self.service_name]
            if not self._env.get(name, "").strip()
        ]
        if missing:
            raise ConfigError(
                f"{self.service_name} cannot start without: {', '.join(missing)}. "
                "In prod the deploy renders a per-service env file from "
                "infra/box/env-allowlist.yml; locally, copy .env.example to .env."
            )


def load_settings(env: dict[str, str] | None = None) -> Settings:
    """Load and validate. Raises ``ConfigError`` on anything unsafe.

    ``env`` is injectable so the tests can cover the rules without touching the
    process environment.
    """
    return Settings(dict(os.environ) if env is None else dict(env))


# A '#' starts a comment only at the start of a value or after whitespace.
_COMMENT_RE: Final = re.compile(r"(?:^|\s)#")


def read_dotenv(path: str | Path = ".env") -> dict[str, str]:
    """Parse a ``.env`` file into a dict. Returns ``{}`` if it is not there.

    Only the services started by ``scripts/dev.mjs`` get their environment from
    the supervisor, which has its own parser. Anything run straight from a
    shell — ``make migrate``, the database tests — has to read the file itself,
    and this is that reader.

    Deliberately small: ``KEY=value`` lines, ``#`` comments, blank lines, an
    optional ``export`` prefix and one layer of matching quotes. No variable
    interpolation and no multi-line values, because ``.env.example`` has
    neither and a parser that guesses is worse than one that does not.

    The comment is stripped *before* the value is trimmed, so a line like
    ``GIT_SHA=    # stamped at deploy`` reads as empty rather than as the
    comment text.
    """
    text = Path(path)
    if not text.is_file():
        return {}

    out: dict[str, str] = {}
    for raw in text.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export ") :]
        if "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        if not key:
            continue

        trimmed = value.strip()
        if len(trimmed) >= 2 and trimmed[0] == trimmed[-1] and trimmed[0] in "\"'":
            # A quoted value may legitimately contain a '#', so only an
            # unquoted one has a trailing comment to strip.
            out[key] = trimmed[1:-1]
            continue

        # The comment is cut from the *untrimmed* value, which is the whole
        # point. `.env.example` has `GIT_SHA=    # stamped at deploy`: trim
        # first and the value starts with '#', so a parser looking for ' #'
        # finds nothing and returns the comment text as the git sha — which
        # then appears in every log line.
        #
        # A '#' only starts a comment at the beginning or after whitespace, so
        # `KEY=a#b` keeps its hash.
        comment = _COMMENT_RE.search(value)
        out[key] = (value[: comment.start()] if comment else value).strip()

    return out


def dotenv_into_environ(path: str | Path = ".env") -> None:
    """Fill gaps in ``os.environ`` from ``.env``. Never overwrites.

    The real environment wins, so CI — which sets variables directly and ships
    no ``.env`` — behaves the same as a laptop that has one.
    """
    for key, value in read_dotenv(path).items():
        os.environ.setdefault(key, value)
