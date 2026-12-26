"""Module 3 settings: everything numeric here is config, not a literal.

Every value marked ``Assumption`` is a build default from the spec or the PRD
that the owner can change by setting the environment variable named beside it.
``fortitude_core.config.Settings`` still owns the database URLs, the cookie
name and domain, the session length and the OTP pepper; this adds the rest.
"""

from __future__ import annotations

import hashlib
import hmac
import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Final

import structlog

from fortitude_core.config import ConfigError, Settings, load_settings

log = structlog.get_logger("fortitude_api.config")

__all__ = ["ApiConfig", "beta_passcode_digest", "load_api_config"]

_DEFAULT_PUSH_HOSTS: Final = (
    "fcm.googleapis.com",
    "updates.push.services.mozilla.com",
    "push.apple.com",
    "notify.windows.com",
)


def _int(env: Mapping[str, str], name: str, default: int) -> int:
    raw = env.get(name, "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError as error:
        raise ConfigError(f"{name} must be a whole number, got {raw!r}") from error


def _csv(env: Mapping[str, str], name: str, default: tuple[str, ...]) -> tuple[str, ...]:
    raw = env.get(name, "").strip()
    if not raw:
        return default
    return tuple(part.strip() for part in raw.split(",") if part.strip())


@dataclass(frozen=True, slots=True)
class ApiConfig:
    """Validated settings for the api's Module 3 routes."""

    settings: Settings

    # --- one-time codes (G2) -------------------------------------------------
    otp_length: int = 6
    otp_ttl_seconds: int = 600
    otp_max_attempts: int = 5
    otp_max_sends_per_hour: int = 5
    # Assumption: a per-IP ceiling on top of the per-account one.
    otp_max_sends_per_ip_hour: int = 20
    otp_max_verifies_per_ip_hour: int = 60
    # Wrong shared-passcode tries (security review 26 Nov, R2). All three are
    # Assumptions, and process-local like the other limiters (a restart clears
    # them). The per-address cap blocks only that address, so one caller can
    # never lock other testers out. The overall count past the alert line is
    # logged and audited once. Only the much higher overall ceiling pauses the
    # passcode for everyone, for the hour (emailed codes still work).
    passcode_max_failures_per_ip_hour: int = 10
    passcode_alert_failures_per_hour: int = 50
    passcode_max_failures_per_hour: int = 1000
    invite_ttl_hours: int = 72
    # The shared secret the web proxy sends beside the real client address
    # (ADR 0010). Empty = off: the forwarded address is never believed.
    proxy_token: bytes = b""
    max_active_sessions: int = 3

    # --- access requests (G1) ------------------------------------------------
    # Assumption: 3 requests per IP per hour.
    access_requests_per_ip_hour: int = 3
    beta_size: int = 10
    note_max_chars: int = 200

    # --- terms (G4) ----------------------------------------------------------
    # Assumption: placeholder version until the owner supplies the text.
    terms_version: str = "terms-2026-11-v1"

    # --- paper account (G6) --------------------------------------------------
    # Assumption: Rs 25,000 start and Rs 500 default risk (PRD), in paise.
    paper_default_start_paise: int = 2_500_000
    paper_default_risk_paise: int = 50_000
    # Assumption: Rs 10,000 to Rs 10,00,000 in steps of Rs 1,000.
    paper_min_start_paise: int = 1_000_000
    paper_max_start_paise: int = 100_000_000
    paper_step_paise: int = 100_000

    # --- trade sizing, Option A (docs/design/kisa/trade-options.html) --------
    # Assumption: "Choose leverage" holds capital at Rs 20,000; "Choose capital"
    # holds leverage at 2x. The capital slider runs Rs 10,000 to Rs 50,000 in
    # Rs 5,000 steps, never above his free money. Leverage stays 1x to 5x (rule 2).
    sizing_default_capital_paise: int = 2_000_000
    sizing_default_leverage: int = 2
    sizing_min_capital_paise: int = 1_000_000
    sizing_max_capital_paise: int = 5_000_000
    sizing_capital_step_paise: int = 500_000

    # --- tightening a limit (K1) and feedback (Z4) ---------------------------
    # Assumption: no rupee limit goes below Rs 100, so a slip of the thumb
    # cannot leave a limit no trade could fit inside.
    limits_min_loss_paise: int = 10_000
    # Assumption: 5 notes an hour and 20 a day per trader is plenty for a beta,
    # and stops a stuck button filling the table.
    feedback_per_hour: int = 5
    feedback_per_day: int = 20

    # --- quiet hours (N2) ----------------------------------------------------
    quiet_step_minutes: int = 30

    # --- readiness (R4) ------------------------------------------------------
    # Assumption: /readyz fails once the freshest stored price is older than
    # two minutes. Ingest polls every 2 s, so this is ingest stopped, not a blip.
    readyz_max_price_age_seconds: int = 120

    # --- nudges (T12) --------------------------------------------------------
    # Every trigger is spec 04's default (Assumption). `fortitude_api.nudges`
    # reads them from here and nowhere else.
    # A cost line needs this many of his own trades with the pattern, and as
    # many without it to compare against.
    nudge_cost_min_trades: int = 5
    # Revenge trade: an entry on the same instrument this soon after a stop.
    nudge_revenge_window_minutes: int = 120
    # Sizing up: "his usual" is the average risk of his last this-many trades,
    # and there is no sizing nudge until he has the minimum.
    nudge_sizing_lookback_trades: int = 20
    # Overtrading: more trades today than his daily average plus this many,
    # over the days he traded in the lookback, once he has the minimum days.
    nudge_overtrading_margin: int = 2
    nudge_overtrading_lookback_days: int = 30
    nudge_overtrading_min_days: int = 5
    # Late night, when he has set no quiet hours of his own: 23:00 to 07:00 IST.
    nudge_late_start_hour_ist: int = 23
    nudge_late_end_hour_ist: int = 7
    # "Wait 30 minutes" holds the card this long.
    nudge_hold_minutes: int = 30
    # At most this many nudges on one card, the costliest first.
    nudge_max_per_card: int = 2
    # How far back his history is read for a nudge.
    nudge_history_days: int = 90

    # --- push (G10) ----------------------------------------------------------
    vapid_public_key: str = ""
    vapid_private_key: str = field(default="", repr=False)
    vapid_subject: str = "mailto:ops@fortitude.example"
    push_host_suffixes: tuple[str, ...] = _DEFAULT_PUSH_HOSTS
    # Assumption: the install banner can be dismissed for 7 days.
    banner_dismiss_days: int = 7

    # --- email ---------------------------------------------------------------
    smtp_host: str = "localhost"
    smtp_port: int = 1025
    smtp_username: str = ""
    smtp_password: str = field(default="", repr=False)
    smtp_from: str = "Fortitude <no-reply@fortitude.example>"
    # Assumption: no SMS provider is chosen; email is the only live channel.
    sms_enabled: bool = False

    # --- routing (G5) --------------------------------------------------------
    # Screens not built yet; a route to one of them falls back to S12.
    unbuilt_screens: tuple[str, ...] = ()

    csrf_header_name: str = "X-Fortitude-CSRF"

    # --- beta passcode (owner-accepted, beta only) ---------------------------
    # A shared passcode an approved, non-admin trader may type in place of the
    # emailed code while there is no email provider. Off unless BOTH
    # BETA_PASSCODE_ENABLED is true and BETA_PASSCODE is set. Only a keyed hash
    # is kept: the passcode itself never sits on this object, so it cannot
    # reach a repr, a log line or a response.
    beta_passcode_hash: bytes = field(default=b"", repr=False)

    # The open beta (ADR 0011): a new access request is approved on the spot,
    # by the system, so friends get in with the link and the shared passcode.
    # Read only through ``open_beta_on``: without the passcode there is no way
    # in for an approved trader, so the flag alone does nothing.
    beta_auto_approve: bool = False

    # Each trader's own code in place of the shared one (ADR 0014). Read only
    # through ``personal_codes_on``: it needs the passcode settings above.
    beta_personal_codes: bool = False

    @property
    def beta_passcode_on(self) -> bool:
        return bool(self.beta_passcode_hash)

    @property
    def open_beta_on(self) -> bool:
        # Never with personal codes: he would be let in with no code to sign in with.
        return self.beta_auto_approve and self.beta_passcode_on and not self.beta_personal_codes

    @property
    def personal_codes_on(self) -> bool:
        return self.beta_personal_codes and self.beta_passcode_on

    @property
    def is_prod(self) -> bool:
        return self.settings.is_prod

    @property
    def pepper(self) -> bytes:
        return self.settings.otp_pepper.encode("utf-8")

    @property
    def session_ttl_seconds(self) -> int:
        return self.settings.session_ttl_days * 86_400

    def risk_for(self, start_paise: int) -> int:
        """Default risk per trade for an account of ``start_paise``, in paise.

        The default account maps to the configured default risk; any other
        amount scales in proportion (Rs 500 on Rs 25,000 is 2%).
        """
        return start_paise * self.paper_default_risk_paise // self.paper_default_start_paise


# Assumption: a shared passcode shorter than this is too easy to guess.
BETA_PASSCODE_MIN_LENGTH: Final = 8
BETA_PASSCODE_MAX_LENGTH: Final = 64


def beta_passcode_digest(pepper: bytes, passcode: str) -> bytes:
    """The keyed hash a typed passcode is compared against, in constant time."""
    message = b"beta-passcode\x00" + passcode.encode("utf-8")
    return hmac.new(pepper, message, hashlib.sha256).digest()


def _beta_passcode_hash(source: Mapping[str, str], pepper: bytes) -> bytes:
    enabled = source.get("BETA_PASSCODE_ENABLED", "false").strip().lower() in {"1", "true", "yes"}
    passcode = source.get("BETA_PASSCODE", "").strip()
    if not enabled or not passcode:
        return b""
    # Both messages name the variable, never its value.
    if not BETA_PASSCODE_MIN_LENGTH <= len(passcode) <= BETA_PASSCODE_MAX_LENGTH:
        raise ConfigError(
            f"BETA_PASSCODE must be {BETA_PASSCODE_MIN_LENGTH} to "
            f"{BETA_PASSCODE_MAX_LENGTH} characters"
        )
    if any(ch.isspace() for ch in passcode):
        raise ConfigError("BETA_PASSCODE must not contain spaces")
    return beta_passcode_digest(pepper, passcode)


PROXY_TOKEN_MIN_LENGTH: Final = 32


def _proxy_token(source: Mapping[str, str]) -> bytes:
    token = source.get("FORTITUDE_PROXY_TOKEN", "").strip()
    if not token:
        return b""
    # The message names the variable, never its value.
    if len(token) < PROXY_TOKEN_MIN_LENGTH:
        raise ConfigError(
            f"FORTITUDE_PROXY_TOKEN must be at least {PROXY_TOKEN_MIN_LENGTH} characters"
        )
    return token.encode("utf-8")


def load_api_config(env: Mapping[str, str] | None = None) -> ApiConfig:
    """Load and validate. Raises ``ConfigError`` on anything unsafe."""
    source = dict(os.environ) if env is None else dict(env)
    settings = load_settings(source)
    config = ApiConfig(
        settings=settings,
        otp_length=_int(source, "OTP_LENGTH", 6),
        otp_ttl_seconds=_int(source, "OTP_TTL_SECONDS", 600),
        otp_max_attempts=_int(source, "OTP_MAX_ATTEMPTS", 5),
        otp_max_sends_per_hour=_int(source, "OTP_MAX_SENDS_PER_HOUR", 5),
        otp_max_sends_per_ip_hour=_int(source, "OTP_MAX_SENDS_PER_IP_HOUR", 20),
        otp_max_verifies_per_ip_hour=_int(source, "OTP_MAX_VERIFIES_PER_IP_HOUR", 60),
        passcode_max_failures_per_ip_hour=_int(source, "PASSCODE_MAX_FAILURES_PER_IP_HOUR", 10),
        passcode_alert_failures_per_hour=_int(source, "PASSCODE_ALERT_FAILURES_PER_HOUR", 50),
        passcode_max_failures_per_hour=_int(source, "PASSCODE_MAX_FAILURES_PER_HOUR", 1000),
        access_requests_per_ip_hour=_int(source, "ACCESS_REQUESTS_PER_IP_HOUR", 3),
        proxy_token=_proxy_token(source),
        invite_ttl_hours=_int(source, "INVITE_TTL_HOURS", 72),
        terms_version=source.get("TERMS_VERSION", "terms-2026-11-v1").strip(),
        paper_default_start_paise=_int(source, "PAPER_DEFAULT_START_PAISE", 2_500_000),
        paper_default_risk_paise=_int(source, "PAPER_DEFAULT_RISK_PAISE", 50_000),
        paper_min_start_paise=_int(source, "PAPER_MIN_START_PAISE", 1_000_000),
        paper_max_start_paise=_int(source, "PAPER_MAX_START_PAISE", 100_000_000),
        paper_step_paise=_int(source, "PAPER_STEP_PAISE", 100_000),
        sizing_default_capital_paise=_int(source, "SIZING_DEFAULT_CAPITAL_PAISE", 2_000_000),
        sizing_default_leverage=min(5, max(1, _int(source, "SIZING_DEFAULT_LEVERAGE", 2))),
        sizing_min_capital_paise=_int(source, "SIZING_MIN_CAPITAL_PAISE", 1_000_000),
        sizing_max_capital_paise=_int(source, "SIZING_MAX_CAPITAL_PAISE", 5_000_000),
        sizing_capital_step_paise=_int(source, "SIZING_CAPITAL_STEP_PAISE", 500_000),
        limits_min_loss_paise=_int(source, "LIMITS_MIN_LOSS_PAISE", 10_000),
        feedback_per_hour=_int(source, "FEEDBACK_PER_HOUR", 5),
        feedback_per_day=_int(source, "FEEDBACK_PER_DAY", 20),
        vapid_public_key=source.get("VAPID_PUBLIC_KEY", "").strip(),
        vapid_private_key=source.get("VAPID_PRIVATE_KEY", "").strip(),
        vapid_subject=source.get("VAPID_SUBJECT", "mailto:ops@fortitude.example").strip(),
        push_host_suffixes=_csv(source, "PUSH_HOST_SUFFIXES", _DEFAULT_PUSH_HOSTS),
        smtp_host=source.get("SMTP_HOST", "localhost").strip(),
        smtp_port=_int(source, "SMTP_PORT", 1025),
        smtp_username=source.get("SMTP_USERNAME", "").strip(),
        smtp_password=source.get("SMTP_PASSWORD", "").strip(),
        smtp_from=source.get("SMTP_FROM", "Fortitude <no-reply@fortitude.example>").strip(),
        sms_enabled=source.get("SMS_OTP_ENABLED", "false").strip().lower() in {"1", "true", "yes"},
        unbuilt_screens=_csv(source, "UNBUILT_SCREENS", ()),
        csrf_header_name=source.get("CSRF_HEADER_NAME", "X-Fortitude-CSRF").strip(),
        readyz_max_price_age_seconds=_int(source, "READYZ_MAX_PRICE_AGE_SECONDS", 120),
        nudge_cost_min_trades=_int(source, "NUDGE_COST_MIN_TRADES", 5),
        nudge_revenge_window_minutes=_int(source, "NUDGE_REVENGE_WINDOW_MINUTES", 120),
        nudge_sizing_lookback_trades=_int(source, "NUDGE_SIZING_LOOKBACK_TRADES", 20),
        nudge_overtrading_margin=_int(source, "NUDGE_OVERTRADING_MARGIN", 2),
        nudge_overtrading_lookback_days=_int(source, "NUDGE_OVERTRADING_LOOKBACK_DAYS", 30),
        nudge_overtrading_min_days=_int(source, "NUDGE_OVERTRADING_MIN_DAYS", 5),
        nudge_late_start_hour_ist=_int(source, "NUDGE_LATE_START_HOUR_IST", 23),
        nudge_late_end_hour_ist=_int(source, "NUDGE_LATE_END_HOUR_IST", 7),
        nudge_hold_minutes=_int(source, "NUDGE_HOLD_MINUTES", 30),
        nudge_max_per_card=_int(source, "NUDGE_MAX_PER_CARD", 2),
        nudge_history_days=_int(source, "NUDGE_HISTORY_DAYS", 90),
        beta_passcode_hash=_beta_passcode_hash(source, settings.otp_pepper.encode("utf-8")),
        beta_auto_approve=source.get("BETA_AUTO_APPROVE", "false").strip().lower()
        in {"1", "true", "yes"},
        beta_personal_codes=source.get("BETA_PERSONAL_CODES", "false").strip().lower()
        in {"1", "true", "yes"},
    )
    # Said once, at start, so a switch that does nothing is not a surprise.
    if config.beta_personal_codes and not config.beta_passcode_on:
        log.warning(
            "beta_personal_codes_ignored",
            reason="BETA_PERSONAL_CODES needs BETA_PASSCODE_ENABLED and BETA_PASSCODE",
        )
    if config.beta_auto_approve and not config.open_beta_on:
        log.warning(
            "beta_auto_approve_ignored",
            reason="BETA_AUTO_APPROVE needs BETA_PASSCODE_ENABLED and BETA_PASSCODE, "
            "and BETA_PERSONAL_CODES off",
        )
    elif config.open_beta_on:
        log.info("open_beta_on")
    if not (
        0 <= config.nudge_late_start_hour_ist <= 23 and 0 <= config.nudge_late_end_hour_ist <= 23
    ):
        raise ConfigError("NUDGE_LATE_*_HOUR_IST must be an hour of the day, 0 to 23")
    if config.nudge_cost_min_trades < 1 or config.nudge_hold_minutes < 1:
        raise ConfigError("NUDGE_COST_MIN_TRADES and NUDGE_HOLD_MINUTES must be at least 1")
    if config.paper_step_paise <= 0 or config.paper_default_start_paise <= 0:
        raise ConfigError("paper account amounts must be positive")
    if not (
        config.paper_min_start_paise
        <= config.paper_default_start_paise
        <= config.paper_max_start_paise
    ):
        raise ConfigError("PAPER_DEFAULT_START_PAISE must sit inside the allowed range")
    if (
        not (1 <= config.passcode_alert_failures_per_hour <= config.passcode_max_failures_per_hour)
        or config.passcode_max_failures_per_ip_hour < 1
    ):
        raise ConfigError(
            "PASSCODE_MAX_FAILURES_PER_IP_HOUR must be at least 1, and "
            "PASSCODE_ALERT_FAILURES_PER_HOUR between 1 and PASSCODE_MAX_FAILURES_PER_HOUR"
        )
    if config.otp_max_attempts > 5:
        raise ConfigError("OTP_MAX_ATTEMPTS above 5 breaks the sign_in_codes constraint")
    return config
