"""Small pure pieces: hashing, contacts, the limiter, config."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from api_helpers import ENV

from fortitude_api import security
from fortitude_api.config import load_api_config
from fortitude_api.ratelimit import SlidingWindowLimiter
from fortitude_core.config import ConfigError

PEPPER = b"unit-test-pepper"


def test_codes_are_six_digits_and_hash_to_32_bytes() -> None:
    for _ in range(50):
        code = security.new_otp(6)
        assert len(code) == 6 and code.isdigit()
    uid = uuid4()
    digest = security.hash_code(PEPPER, uid, "email", "123456")
    assert len(digest) == 32
    assert digest != security.hash_code(PEPPER, uid, "phone", "123456")
    assert digest != security.hash_code(PEPPER, uuid4(), "email", "123456")
    assert digest != security.hash_code(b"other", uid, "email", "123456")


def test_invite_secret_is_32_bytes_of_entropy() -> None:
    assert len(security.new_invite_secret()) >= 43  # 32 bytes, url-safe base64
    assert security.new_invite_secret() != security.new_invite_secret()


def test_invite_and_cookie_splitting() -> None:
    uid = uuid4()
    assert security.split_invite(f"{uid}.abc") == (uid, "abc")
    for bad in ("", "abc", f"{uid}", f"{uid}.", "not-a-uuid.abc", f"{uid}." + "x" * 200):
        assert security.split_invite(bad) is None


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("9812345678", "+919812345678"),
        ("+91 98123 45678", "+919812345678"),
        ("919812345678", "+919812345678"),
        ("0091-9812345678", "+919812345678"),
        ("1234567890", None),
        ("+14155550123", None),
        ("98123", None),
    ],
)
def test_phone_numbers_normalise_to_indian_e164(raw: str, expected: str | None) -> None:
    assert security.normalise_phone(raw) == expected


def test_contacts_and_masks() -> None:
    assert security.normalise_email("  Ravi@Example.COM ") == "ravi@example.com"
    assert security.normalise_email("nope") is None
    assert security.normalise_contact("a@b.co").email == "a@b.co"  # type: ignore[union-attr]
    assert security.normalise_contact("9812345678").phone == "+919812345678"  # type: ignore[union-attr]
    assert security.mask_contact("ravi@example.com") == "r***@example.com"
    assert security.mask_contact("+919812345678") == "+91*******678"


def test_csrf_depends_on_the_session_token() -> None:
    assert security.csrf_for(PEPPER, "a") != security.csrf_for(PEPPER, "b")
    assert security.csrf_for(PEPPER, "a") == security.csrf_for(PEPPER, "a")


def test_limiter_blocks_then_releases() -> None:
    now = [datetime(2026, 11, 9, tzinfo=UTC)]
    limiter = SlidingWindowLimiter(2, 60, lambda: now[0])
    assert limiter.take("k") == 0
    assert limiter.take("k") == 0
    assert limiter.take("k") == 60
    now[0] += timedelta(seconds=30)
    assert limiter.take("k") == 30
    now[0] += timedelta(seconds=31)
    assert limiter.take("k") == 0
    assert limiter.take("other") == 0
    limiter.reset("k")
    assert limiter.check("k") == 0


def test_config_defaults_are_the_prd_numbers() -> None:
    cfg = load_api_config(ENV)
    assert cfg.paper_default_start_paise == 2_500_000
    assert cfg.paper_default_risk_paise == 50_000
    assert cfg.risk_for(2_500_000) == 50_000
    assert cfg.risk_for(5_000_000) == 100_000
    assert cfg.otp_ttl_seconds == 600 and cfg.otp_max_attempts == 5
    assert cfg.otp_max_sends_per_hour == 5 and cfg.invite_ttl_hours == 72
    assert cfg.session_ttl_seconds == 30 * 86_400


def test_config_is_overridable_and_validated() -> None:
    cfg = load_api_config(
        {**ENV, "PAPER_DEFAULT_START_PAISE": "5000000", "PAPER_DEFAULT_RISK_PAISE": "100000"}
    )
    assert cfg.paper_default_start_paise == 5_000_000
    with pytest.raises(ConfigError):
        load_api_config({**ENV, "OTP_MAX_ATTEMPTS": "9"})
    with pytest.raises(ConfigError):
        load_api_config({**ENV, "PAPER_DEFAULT_START_PAISE": "1"})
    with pytest.raises(ConfigError):
        load_api_config({**ENV, "OTP_LENGTH": "six"})
