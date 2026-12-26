"""Config refuses to start on anything unsafe (handover section 7).

A service that starts with the wrong settings is worse than one that does not
start: it looks healthy. Every rule below fails at **start-up**, not on first
use, so a misconfiguration is discovered by the deploy rather than by a trader.

The rules that survive the paper-trading pivot:

- ``DELTA_ENV=live`` without ``LIVE_TRADING_ENABLED=true`` and a non-empty
  allow-list
- a ``[secret]`` variable missing for the running service
- ``SESSION_COOKIE_DOMAIN`` not matching ``APP_ORIGIN`` in prod
- ``RISK_MAX_LEVERAGE > 5``
- cooldown below 30 minutes, or more than 2 stop-outs a day (tighten-only)

**Gone with the signer.** Two rules used to live here and no longer can:
``FORTITUDE_ENV=prod`` with ``KMS_MODE=local``, and the signer's loopback TCP
transport refused in prod. Both protected key custody, and paper trading has no
key to protect. The live lock below is kept on purpose even though nothing can
act on it - see the module docstring in ``config.py``.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

import pytest

from fortitude_core.config import ConfigError, Settings, load_settings


def dsn(role: str) -> str:
    return f"postgresql+psycopg://fortitude_{role}:dev_{role}_pw@localhost:5432/fortitude"


# A local set that passes. Each test breaks exactly one thing.
LOCAL: dict[str, str] = {
    "FORTITUDE_ENV": "local",
    "SERVICE_NAME": "api",
    "APP_ORIGIN": "http://localhost:3000",
    "API_ORIGIN": "http://localhost:8000",
    "SESSION_COOKIE_DOMAIN": "localhost",
    "DELTA_ENV": "testnet",
    "OTP_PEPPER": "dev-pepper-at-least-32-bytes-base64==",
    "DATABASE_URL_APP": dsn("app"),
    "DATABASE_URL_SYSTEM": dsn("system"),
    "DATABASE_URL_AGENT": dsn("agent"),
}

# The same, for prod: the cookie domain matches the origin.
PROD: dict[str, str] = {
    **LOCAL,
    "FORTITUDE_ENV": "prod",
    "APP_ORIGIN": "https://app.fortitude.example",
    "API_ORIGIN": "https://api.fortitude.example",
    "SESSION_COOKIE_DOMAIN": ".fortitude.example",
}


def load(**overrides: Any) -> Settings:
    env = {**LOCAL, **{k: str(v) for k, v in overrides.items()}}
    return load_settings(env=env)


def load_prod(**overrides: Any) -> Settings:
    env = {**PROD, **{k: str(v) for k, v in overrides.items()}}
    return load_settings(env=env)


class TestTheHappyPaths:
    def test_the_local_defaults_load(self) -> None:
        settings = load()
        assert settings.fortitude_env == "local"
        assert settings.delta_env == "testnet"
        assert settings.live_trading_enabled is False

    def test_prod_on_the_testnet_data_host_loads(self) -> None:
        settings = load_prod()
        assert settings.fortitude_env == "prod"
        assert settings.delta_env == "testnet"

    def test_every_service_name_is_accepted(self) -> None:
        for service in ("api", "engine", "agent", "worker", "notifier"):
            assert load(SERVICE_NAME=service).service_name == service

    def test_the_signer_is_no_longer_a_service(self) -> None:
        """Paper trading has no key to decrypt, so there is nothing to sign."""
        with pytest.raises(ConfigError, match="SERVICE_NAME"):
            load(SERVICE_NAME="signer")

    def test_an_unknown_service_name_is_not(self) -> None:
        with pytest.raises(ConfigError, match="SERVICE_NAME"):
            load(SERVICE_NAME="trader")


class TestTheLiveLock:
    """Three settings, all three required, and Claude Code sets none.

    Kept after the pivot: nothing can reach a live venue, but the lock is the
    piece a future live build would otherwise have to remember to re-add.
    """

    def test_live_without_the_enable_flag_is_refused(self) -> None:
        with pytest.raises(ConfigError, match="LIVE_TRADING_ENABLED"):
            load_prod(DELTA_ENV="live", LIVE_TRADING_ALLOWED_USER_IDS="a-user-id")

    def test_live_without_an_allow_list_is_refused(self) -> None:
        with pytest.raises(ConfigError, match="LIVE_TRADING_ALLOWED_USER_IDS"):
            load_prod(DELTA_ENV="live", LIVE_TRADING_ENABLED="true")

    def test_live_with_an_empty_allow_list_is_refused(self) -> None:
        with pytest.raises(ConfigError, match="LIVE_TRADING_ALLOWED_USER_IDS"):
            load_prod(
                DELTA_ENV="live",
                LIVE_TRADING_ENABLED="true",
                LIVE_TRADING_ALLOWED_USER_IDS="   ,  ,",
            )

    def test_live_with_all_three_is_allowed(self) -> None:
        """It has to be possible, or the founder could never go live."""
        settings = load_prod(
            DELTA_ENV="live",
            LIVE_TRADING_ENABLED="true",
            LIVE_TRADING_ALLOWED_USER_IDS="6b0f3f2e-6c2a-4f1e-9a3b-1d2c3e4f5a6b",
        )
        assert settings.delta_env == "live"
        assert settings.live_trading_allowed_user_ids == ["6b0f3f2e-6c2a-4f1e-9a3b-1d2c3e4f5a6b"]

    def test_the_enable_flag_alone_on_testnet_changes_nothing(self) -> None:
        settings = load(LIVE_TRADING_ENABLED="true")
        assert settings.delta_env == "testnet"
        assert settings.is_live is False

    def test_the_market_data_host_can_be_production_without_enabling_anything(self) -> None:
        """Real history is on the production host; reading it must not unlock trading."""
        settings = load(MARKET_DATA_HOST="production")
        assert settings.delta_env == "testnet"
        assert settings.is_live is False
        assert settings.market_data_env == "live"
        assert settings.market_data_rest_url == settings.delta_live_rest_url
        # the old property is untouched: it still follows DELTA_ENV alone
        assert settings.delta_rest_url == settings.delta_testnet_rest_url

    def test_production_data_host_plus_the_enable_flag_is_still_not_live(self) -> None:
        settings = load(MARKET_DATA_HOST="production", LIVE_TRADING_ENABLED="true")
        assert settings.is_live is False

    def test_the_market_data_host_defaults_to_following_delta_env(self) -> None:
        settings = load()
        assert settings.market_data_env == "testnet"
        assert settings.market_data_rest_url == settings.delta_testnet_rest_url

    def test_a_bad_market_data_host_is_refused(self) -> None:
        with pytest.raises(ConfigError, match="MARKET_DATA_HOST"):
            load(MARKET_DATA_HOST="mainnet")

    def test_is_live_needs_all_three(self) -> None:
        assert load().is_live is False
        assert load_prod(
            DELTA_ENV="live",
            LIVE_TRADING_ENABLED="true",
            LIVE_TRADING_ALLOWED_USER_IDS="6b0f3f2e-6c2a-4f1e-9a3b-1d2c3e4f5a6b",
        ).is_live


class TestMissingSecretsForTheRunningService:
    """ "Each service reads only its own variables" - handover 7."""

    def test_the_api_needs_its_own_database_url(self) -> None:
        with pytest.raises(ConfigError, match="DATABASE_URL_APP"):
            load(SERVICE_NAME="api", DATABASE_URL_APP="")

    def test_the_api_needs_the_otp_pepper(self) -> None:
        with pytest.raises(ConfigError, match="OTP_PEPPER"):
            load(SERVICE_NAME="api", OTP_PEPPER="")

    def test_the_engine_needs_the_system_url(self) -> None:
        with pytest.raises(ConfigError, match="DATABASE_URL_SYSTEM"):
            load(SERVICE_NAME="engine", DATABASE_URL_SYSTEM="")

    def test_the_engine_does_not_need_the_app_url(self) -> None:
        """Each service needs its own role's URL and no other."""
        assert load(SERVICE_NAME="engine", DATABASE_URL_APP="").service_name == "engine"

    def test_the_engine_does_not_need_the_otp_pepper(self) -> None:
        assert load(SERVICE_NAME="engine", OTP_PEPPER="").service_name == "engine"

    def test_each_service_gets_its_own_role(self) -> None:
        """TB2 as a table: the role is the boundary, not a preference."""
        for service, role in (
            ("api", "fortitude_app"),
            ("engine", "fortitude_system"),
            ("worker", "fortitude_system"),
            ("notifier", "fortitude_system"),
            ("agent", "fortitude_agent"),
        ):
            assert role in load(SERVICE_NAME=service).database_url()

    def test_the_api_is_never_given_the_system_url(self) -> None:
        """TB2: the api must not be able to connect as fortitude_system."""
        settings = load(
            SERVICE_NAME="api",
            DATABASE_URL_SYSTEM="postgresql+psycopg://fortitude_system:p@localhost:5432/fortitude",
        )
        assert settings.database_url() == settings.database_url_app
        assert "fortitude_system" not in (settings.database_url() or "")


class TestTheCookieDomain:
    def test_a_mismatch_is_refused_in_prod(self) -> None:
        """TB1: the session cookie has to be same-site or sign-in silently fails."""
        with pytest.raises(ConfigError, match="SESSION_COOKIE_DOMAIN"):
            load_prod(SESSION_COOKIE_DOMAIN=".elsewhere.example")

    def test_the_parent_domain_matches_the_app_origin(self) -> None:
        assert load_prod(SESSION_COOKIE_DOMAIN=".fortitude.example").session_cookie_domain == (
            ".fortitude.example"
        )

    def test_the_exact_host_also_matches(self) -> None:
        assert (
            load_prod(SESSION_COOKIE_DOMAIN="app.fortitude.example").session_cookie_domain
            == "app.fortitude.example"
        )

    def test_a_mismatch_is_tolerated_locally(self) -> None:
        """Local dev uses localhost and a port; the rule would only get in the way."""
        assert load(SESSION_COOKIE_DOMAIN="localhost").session_cookie_domain == "localhost"

    def test_prod_insists_on_https(self) -> None:
        with pytest.raises(ConfigError, match="APP_ORIGIN"):
            load_prod(APP_ORIGIN="http://app.fortitude.example")


class TestRiskLimitsCanOnlyBeTightened:
    """K1 and K2. A config that loosens a signed limit is refused."""

    def test_leverage_above_five_is_refused(self) -> None:
        with pytest.raises(ConfigError, match="RISK_MAX_LEVERAGE"):
            load(RISK_MAX_LEVERAGE="6")

    def test_exactly_five_is_allowed(self) -> None:
        assert load(RISK_MAX_LEVERAGE="5").risk_max_leverage == Decimal("5")

    def test_below_five_is_allowed_because_tighter_is_fine(self) -> None:
        assert load(RISK_MAX_LEVERAGE="3").risk_max_leverage == Decimal("3")

    def test_zero_or_negative_leverage_is_refused(self) -> None:
        for bad in ("0", "-1"):
            with pytest.raises(ConfigError, match="RISK_MAX_LEVERAGE"):
                load(RISK_MAX_LEVERAGE=bad)

    def test_a_cooldown_under_thirty_minutes_is_refused(self) -> None:
        with pytest.raises(ConfigError, match="GUARD_COOLDOWN_MINUTES"):
            load(GUARD_COOLDOWN_MINUTES="29")

    def test_a_longer_cooldown_is_allowed(self) -> None:
        assert load(GUARD_COOLDOWN_MINUTES="60").guard_cooldown_minutes == 60

    def test_more_than_two_stopouts_a_day_is_refused(self) -> None:
        with pytest.raises(ConfigError, match="GUARD_MAX_STOPOUTS_PER_DAY"):
            load(GUARD_MAX_STOPOUTS_PER_DAY="3")

    def test_fewer_stopouts_is_allowed(self) -> None:
        assert load(GUARD_MAX_STOPOUTS_PER_DAY="1").guard_max_stopouts_per_day == 1

    def test_the_forced_close_multiple_cannot_drop_below_three(self) -> None:
        with pytest.raises(ConfigError, match="RISK_LIQ_STOP_MULTIPLE"):
            load(RISK_LIQ_STOP_MULTIPLE="2")

    def test_the_cross_reserve_can_grow_but_never_drop_below_d2s_twenty_percent(self) -> None:
        with pytest.raises(ConfigError, match="RISK_CROSS_RESERVE_BPS"):
            load(RISK_CROSS_RESERVE_BPS="1999")
        assert load(RISK_CROSS_RESERVE_BPS="3000").risk_cross_reserve_bps == 3000

    def test_the_cross_reserve_default_is_the_one_the_engine_uses(self) -> None:
        from fortitude_engine.contracts import CROSS_RESERVE_BPS

        assert load().risk_cross_reserve_bps == CROSS_RESERVE_BPS

    def test_leverage_is_a_decimal_never_a_float(self) -> None:
        """R10: this one feeds the sizing calculation."""
        assert isinstance(load().risk_max_leverage, Decimal)


class TestNothingSignerShapedSurvives:
    """The pivot deleted a process, so its settings must not linger.

    A stale ``SIGNER_*`` or ``KMS_*`` line in someone's ``.env`` has to be
    inert, not half-read: an attribute that still exists is an attribute some
    later module will branch on.
    """

    @pytest.mark.parametrize(
        "attribute",
        [
            "kms_mode",
            "kms_key_arn",
            "signer_transport",
            "signer_socket_path",
            "signer_keys_socket_path",
            "database_url_signer",
        ],
    )
    def test_the_setting_is_gone(self, attribute: str) -> None:
        assert not hasattr(load(), attribute)

    def test_a_leftover_env_line_is_ignored_rather_than_obeyed(self) -> None:
        settings = load(KMS_MODE="local", SIGNER_TRANSPORT="tcp")
        assert settings.fortitude_env == "local"

    def test_a_leftover_env_line_does_not_break_prod_either(self) -> None:
        """The two rules that used to refuse exactly this are gone."""
        settings = load_prod(KMS_MODE="local", SIGNER_TRANSPORT="tcp")
        assert settings.is_prod


class TestEveryFailureNamesTheVariable:
    """A start-up failure nobody can act on is barely better than a crash."""

    @pytest.mark.parametrize(
        ("overrides", "expected"),
        [
            ({"RISK_MAX_LEVERAGE": "9"}, "RISK_MAX_LEVERAGE"),
            ({"GUARD_COOLDOWN_MINUTES": "0"}, "GUARD_COOLDOWN_MINUTES"),
            ({"SERVICE_NAME": "nope"}, "SERVICE_NAME"),
        ],
    )
    def test_the_variable_name_is_in_the_message(
        self, overrides: dict[str, str], expected: str
    ) -> None:
        env = (
            {**PROD, **overrides}
            if overrides.get("FORTITUDE_ENV") == "prod"
            else {
                **LOCAL,
                **overrides,
            }
        )
        with pytest.raises(ConfigError) as caught:
            load_settings(env=env)
        assert expected in str(caught.value)
