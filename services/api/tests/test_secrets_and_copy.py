"""Rule 12 (no secret in a log or a response) and rule 9 (no price-source name in copy)."""

from __future__ import annotations

import ast
import logging
import re
from pathlib import Path
from uuid import UUID

import pytest
import structlog
from api_helpers import World, finish_onboarding, invite_and_sign_in, sign_in

from fortitude_api import copy
from fortitude_core.logging import configure_logging

FORBIDDEN = re.compile(r"delta|exchange|binance|broker account|kyc|deposit|api key", re.I)
URL = re.compile(r"https?://\S+")


def test_no_user_facing_string_names_the_price_source() -> None:
    for s in copy.all_user_facing():
        assert not re.search(r"delta|binance", s, re.I), s


def test_paper_only_copy_never_mentions_real_accounts() -> None:
    # "no real money" is the one sentence allowed to say so.
    for s in copy.all_user_facing():
        if s == copy.REAL_MONEY or s == copy.NOTICE_TEXT:
            continue
        assert not re.search(r"broker account|kyc|deposit|api key", s, re.I), s


def test_source_files_never_put_the_forbidden_names_in_a_string_shown_to_users() -> None:
    """Every string literal in the package, docstrings aside, is checked."""
    root = Path(__file__).resolve().parents[1] / "fortitude_api"
    for path in root.glob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        docstrings = {
            id(node.body[0].value)
            for node in ast.walk(tree)
            if isinstance(node, ast.Module | ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef)
            and node.body
            and isinstance(node.body[0], ast.Expr)
        }
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Constant)
                and isinstance(node.value, str)
                and id(node) not in docstrings
                and re.search(r"\bdelta\b|binance", node.value, re.I)
            ):
                raise AssertionError(f"{path.name}:{node.lineno} names the price source")


async def test_email_bodies_obey_the_same_rules(world: World, admin_id: UUID) -> None:
    headers = await sign_in(world, world.client, "founder@example.com")
    await invite_and_sign_in(world, headers, world.client)
    assert len(world.mailer.sent) >= 3
    for mail in world.mailer.sent:
        # Links carry a 43-character random token, which now and then spells a
        # forbidden word ("kyc", "delta") by chance. The rule is about the words we
        # write, so the link's path is checked separately from the copy around it.
        text = URL.sub("<link>", mail["subject"] + mail["body"])
        assert not FORBIDDEN.search(text), mail["subject"]


async def test_a_code_never_reaches_a_log_line_or_a_response(
    world: World, admin_id: UUID, capsys: pytest.CaptureFixture[str]
) -> None:
    root = logging.getLogger()
    saved_handlers, saved_level = list(root.handlers), root.level
    configure_logging(service="api", env="ci", level="DEBUG", fmt="json")
    try:
        await _run_flow_and_check(world, capsys)
    finally:
        root.handlers, root.level = saved_handlers, saved_level
        structlog.reset_defaults()


async def _run_flow_and_check(world: World, capsys: pytest.CaptureFixture[str]) -> None:
    secrets_seen: set[str] = set()

    headers = await sign_in(world, world.client, "founder@example.com")
    secrets_seen.add(world.mailer.last_code())
    trader, th = await invite_and_sign_in(world, headers, world.client)
    secrets_seen.add(world.mailer.last_code())
    secrets_seen.add(world.mailer.last_invite().split(".", 1)[1])
    await finish_onboarding(trader, th)
    # A wrong guess and an expired code, which are the paths that log.
    other = world.client_for(ip="192.0.2.150")
    await other.post(
        "/v1/auth/otp/send", json={"identifier": "ravi@example.com", "channel": "email"}
    )
    secrets_seen.add(world.mailer.last_code())
    await other.post(
        "/v1/auth/otp/verify", json={"identifier": "ravi@example.com", "code": "000000"}
    )
    world.clock.advance(minutes=11)
    await other.post(
        "/v1/auth/otp/verify",
        json={"identifier": "ravi@example.com", "code": world.mailer.last_code()},
    )
    secrets_seen.add(world.mailer.last_code())
    # A delivery failure, which logs.
    world.mailer.fail = True
    await other.post(
        "/v1/auth/otp/send", json={"identifier": "ravi@example.com", "channel": "email"}
    )

    # The session token is the second half of the cookie.
    for jar_cookie in trader.cookies.jar:
        secrets_seen.add(jar_cookie.value.split(".", 1)[1])
    out = capsys.readouterr().out
    assert out.strip(), "the flow should have logged something"
    for secret in secrets_seen:
        assert not re.search(rf"(?<![w.]){re.escape(secret)}(?![w.])", out), "a secret was logged"


async def test_no_response_body_carries_a_code(world: World, admin_id: UUID) -> None:
    sends = await world.client.post(
        "/v1/auth/otp/send", json={"identifier": "founder@example.com", "channel": "email"}
    )
    code = world.mailer.last_code()
    assert code not in sends.text
    verified = await world.client.post(
        "/v1/auth/otp/verify", json={"identifier": "founder@example.com", "code": code}
    )
    assert code not in verified.text
    for h in verified.headers.values():
        assert code not in h


async def test_codes_and_sessions_are_stored_only_as_hashes(world: World, admin_id: UUID) -> None:
    headers = await sign_in(world, world.client, "founder@example.com")
    code = world.mailer.last_code()
    assert world.store.state.codes
    for c in world.store.state.codes:
        assert isinstance(c["hash"], bytes) and len(c["hash"]) == 32
        assert code.encode() not in c["hash"]
        assert "@" not in c["delivered_to"] or "***" in c["delivered_to"]
    for s in world.store.state.sessions:
        assert len(s["hash"]) == 32
    assert headers


async def test_audit_refuses_a_secret_in_its_inputs(world: World, admin_id: UUID) -> None:
    from fortitude_core.audit import Actor, SecretInAuditPayload, Subject

    async with world.store.user(admin_id) as tx:
        with pytest.raises(SecretInAuditPayload):
            await tx.audit(
                actor=Actor("user", "x"),
                action="session.created",
                subject=Subject("session", "1"),
                inputs={"otp": "123456"},
                payload={},
            )
