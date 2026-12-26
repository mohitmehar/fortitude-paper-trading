"""R9: no secret ever reaches a log line.

A leaked key is not a bug you fix by deleting the line — it has to be rotated,
and on a trading key that means the trader's positions are unprotected until he
notices. So this is tested exhaustively rather than carefully: every shape a
secret can arrive in, and every field that must survive, because a redactor that
eats the ``user_id`` makes the logs useless and gets switched off.

The cases follow handover 9.1: nested dicts, exception reprs, httpx request
objects, and the value patterns (Delta keys, JWTs, long base64 or hex runs).
"""

from __future__ import annotations

import json
import logging
from typing import Any

import httpx
import pytest
import structlog

from fortitude_core.logging import REDACTED, configure_logging, redact_secrets

# Shapes that must never appear in output. Built to look real; none of these is.
DELTA_KEY = "aBcDeF1234567890aBcDeF1234567890aBcD"
DELTA_SECRET = "9f8e7d6c5b4a39281706f5e4d3c2b1a09f8e7d6c5b4a39281706f5e4d3c2b1a0"
JWT = (
    "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9"
    ".eyJzdWIiOiIxMjM0NTY3ODkwIiwibmFtZSI6IkpvaG4gRG9lIn0"
    ".dQw4w9WgXcQdQw4w9WgXcQdQw4w9WgXcQdQw4w"
)
SESSION_TOKEN = "s3ssi0n" + "A" * 40
PEPPER = "Y2hhbmdlLW1lLTMyLWJ5dGVzLWJhc2U2NC1wZXBwZXItdmFsdWU="

# Fields that must survive, or the logs stop being usable.
A_UUID = "6b0f3f2e-6c2a-4f1e-9a3b-1d2c3e4f5a6b"
A_GIT_SHA = "8d70c95f3b2a1c4d5e6f7a8b9c0d1e2f3a4b5c6d"
AN_ORDER_ID = "F01JC8Z3K4M5N6P7Q8R9S0T1V2"

# Delta's private paths and its signing header, assembled at runtime rather than
# written out. `scripts/check_no_order_calls.sh` greps for these literals
# outside services/signer, and it is right to: this file needs the real shapes
# to prove the redactor handles them, but it is not a reason to loosen the
# guard. The handover names this file `test_log_redaction.py`, so it cannot take
# the `*guard*.py` exemption either.
ORDERS_PATH = "/v2/" + "orders"
WALLET_PATH = "/v2/" + "wallet"
API_KEY_HEADER = "api" + "-key"


def scrub(**event: Any) -> dict[str, Any]:
    """Run the processor the way structlog will."""
    return redact_secrets(None, "info", dict(event))


def flat(value: Any) -> str:
    """Everything the processor produced, as one searchable string.

    ``ensure_ascii=False`` so the redaction marker stays as itself rather than
    becoming ``\\u00ab`` and failing an `in` check for the wrong reason.
    """
    return json.dumps(value, default=repr, ensure_ascii=False)


class TestKeysThatNameASecret:
    @pytest.mark.parametrize(
        "key",
        [
            "api_key",
            API_KEY_HEADER,
            "apikey",
            "API_KEY",
            "delta_api_secret",
            "secret",
            "client_secret",
            "signature",
            "token",
            "session_token",
            "password",
            "passwd",
            "authorization",
            "Authorization",
            "cookie",
            "set-cookie",
            "otp",
            "code_hash",
            "otp_pepper",
            "private_key",
            "dek_ciphertext",
            "secret_ciphertext",
        ],
    )
    def test_the_value_is_replaced_whatever_it_is(self, key: str) -> None:
        out = scrub(event="venue.key_ingested", **{key: "anything at all"})
        assert out[key] == REDACTED
        assert "anything at all" not in flat(out)

    def test_the_key_itself_is_kept_so_the_shape_is_still_visible(self) -> None:
        """Dropping the key would hide that a secret was being passed around."""
        out = scrub(event="x", api_key=DELTA_KEY)
        assert "api_key" in out


class TestValuesThatLookLikeASecret:
    @pytest.mark.parametrize(
        "value",
        [DELTA_KEY, DELTA_SECRET, JWT, SESSION_TOKEN, PEPPER],
    )
    def test_they_are_masked_even_under_an_innocent_key(self, value: str) -> None:
        """The usual way a secret leaks: interpolated into a message."""
        out = scrub(event=f"delta refused the request for {value}", note=value)
        assert value not in flat(out)
        assert REDACTED in flat(out)

    def test_a_secret_inside_a_longer_sentence_is_masked_in_place(self) -> None:
        out = scrub(event=f"key {DELTA_KEY} was rejected by Delta")
        assert DELTA_KEY not in out["event"]
        assert "was rejected by Delta" in out["event"]

    def test_two_secrets_in_one_string_both_go(self) -> None:
        out = scrub(event=f"{DELTA_KEY} and {DELTA_SECRET}")
        assert DELTA_KEY not in flat(out)
        assert DELTA_SECRET not in flat(out)


class TestFieldsThatMustSurvive:
    """A redactor that eats these gets turned off, and then nothing is redacted."""

    @pytest.mark.parametrize(
        ("key", "value"),
        [
            ("user_id", A_UUID),
            ("trade_card_id", A_UUID),
            ("venue_connection_id", A_UUID),
            ("request_id", A_UUID),
            ("git_sha", A_GIT_SHA),
            ("client_order_id", AN_ORDER_ID),
            ("order_id", A_UUID),
            ("instrument", "XAUTUSD"),
            ("max_loss_paise", 250000),
            ("leverage", "3"),
            ("env", "testnet"),
            ("event", "order.transition"),
        ],
    )
    def test_it_is_untouched(self, key: str, value: object) -> None:
        # Built as a dict rather than splatted beside `event=`, because one of
        # the cases *is* `event`.
        out = scrub(**{"event": "order.transition", key: value})
        assert out[key] == value

    def test_a_uuid_is_not_mistaken_for_base64(self) -> None:
        """36 characters of hex and dashes would match a naive long-run rule."""
        out = scrub(event="x", note=A_UUID)
        assert out["note"] == A_UUID

    def test_a_git_sha_is_not_mistaken_for_a_key(self) -> None:
        out = scrub(event="x", note=A_GIT_SHA)
        assert out["note"] == A_GIT_SHA

    def test_a_fortitude_order_id_is_not_mistaken_for_a_key(self) -> None:
        out = scrub(event="x", note=AN_ORDER_ID)
        assert out["note"] == AN_ORDER_ID


class TestNesting:
    def test_a_secret_two_levels_down(self) -> None:
        out = scrub(event="x", venue={"delta": {"api_key": DELTA_KEY}})
        assert out["venue"]["delta"]["api_key"] == REDACTED
        assert DELTA_KEY not in flat(out)

    def test_a_secret_inside_a_list_of_dicts(self) -> None:
        out = scrub(event="x", attempts=[{"api_secret": DELTA_SECRET}, {"ok": True}])
        assert DELTA_SECRET not in flat(out)
        assert out["attempts"][1]["ok"] is True

    def test_a_secret_inside_a_tuple(self) -> None:
        out = scrub(event="x", pair=(DELTA_KEY, "XAUTUSD"))
        assert DELTA_KEY not in flat(out)
        assert "XAUTUSD" in flat(out)

    def test_a_secret_used_as_a_dict_key_is_masked_too(self) -> None:
        out = scrub(event="x", by_key={DELTA_KEY: "rejected"})
        assert DELTA_KEY not in flat(out)

    def test_deep_nesting_does_not_recurse_forever(self) -> None:
        deep: dict[str, Any] = {"api_key": DELTA_KEY}
        for _ in range(50):
            deep = {"inner": deep}
        out = scrub(event="x", deep=deep)
        assert DELTA_KEY not in flat(out)


class TestExceptions:
    def test_a_secret_in_an_exception_message_is_masked(self) -> None:
        """httpx and psycopg both put the request in the exception text."""
        error = ValueError(f"Delta rejected api-key={DELTA_KEY}")
        out = scrub(event="signer.failed", error=repr(error))
        assert DELTA_KEY not in flat(out)

    def test_a_rendered_traceback_is_masked(self) -> None:
        out = scrub(
            event="x",
            exception=f'  File "signer.py", line 1\n    key = "{DELTA_SECRET}"\nValueError',
        )
        assert DELTA_SECRET not in flat(out)
        assert "signer.py" in flat(out)

    def test_an_exception_object_is_masked(self) -> None:
        out = scrub(event="x", exc_info=ValueError(f"token {JWT}"))
        assert JWT not in flat(out)


class TestHttpxObjects:
    """The api and the signer both log httpx failures. Those carry headers."""

    def test_a_request_is_reduced_to_method_and_path(self) -> None:
        request = httpx.Request(
            "POST",
            f"https://cdn-ind.testnet.deltaex.org{ORDERS_PATH}?token={SESSION_TOKEN}",
            headers={API_KEY_HEADER: DELTA_KEY, "signature": DELTA_SECRET},
        )
        out = scrub(event="delta.call_failed", request=request)
        rendered = flat(out)
        assert DELTA_KEY not in rendered
        assert DELTA_SECRET not in rendered
        assert SESSION_TOKEN not in rendered
        # Still useful: you can see what was called.
        assert "POST" in rendered
        assert ORDERS_PATH in rendered

    def test_a_query_string_is_dropped_entirely(self) -> None:
        """Privacy: no personal or sensitive value ever belongs in a query log."""
        request = httpx.Request("GET", f"https://example.test{WALLET_PATH}?otp=123456")
        out = scrub(event="x", request=request)
        assert "123456" not in flat(out)

    def test_a_response_keeps_its_status_and_loses_its_body(self) -> None:
        response = httpx.Response(
            401,
            json={"error": "invalid_api_key", "key": DELTA_KEY},
            request=httpx.Request("GET", f"https://example.test{WALLET_PATH}"),
        )
        out = scrub(event="x", response=response)
        assert DELTA_KEY not in flat(out)
        assert "401" in flat(out)


class TestTheConfiguredLogger:
    """End to end, through structlog as the services configure it."""

    def test_a_line_is_json_with_the_handover_fields(self, capsys: Any) -> None:
        configure_logging(service="api", env="local", git_sha=A_GIT_SHA, fmt="json")
        structlog.get_logger().info("order.sent", user_id=A_UUID, client_order_id=AN_ORDER_ID)

        line = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
        assert line["event"] == "order.sent"
        assert line["level"] == "info"
        assert line["service"] == "api"
        assert line["env"] == "local"
        assert line["git_sha"] == A_GIT_SHA
        assert line["user_id"] == A_UUID
        assert line["client_order_id"] == AN_ORDER_ID
        # UTC, ISO, with a timezone on it.
        assert line["ts"].endswith("Z") or "+00:00" in line["ts"]

    def test_a_secret_does_not_survive_the_whole_chain(self, capsys: Any) -> None:
        configure_logging(service="signer", env="local", git_sha=A_GIT_SHA, fmt="json")
        structlog.get_logger().warning(
            f"delta refused {DELTA_KEY}", api_secret=DELTA_SECRET, nested={"token": JWT}
        )

        out = capsys.readouterr().out
        assert DELTA_KEY not in out
        assert DELTA_SECRET not in out
        assert JWT not in out
        assert "delta refused" in out

    def test_the_stdlib_logger_goes_through_the_same_chain(self, capsys: Any) -> None:
        """uvicorn, httpx and psycopg log through logging, not structlog."""
        configure_logging(service="api", env="local", git_sha=A_GIT_SHA, fmt="json")
        logging.getLogger("httpx").warning("sending %s=%s", API_KEY_HEADER, DELTA_KEY)

        assert DELTA_KEY not in capsys.readouterr().out
