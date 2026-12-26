# ruff: noqa: E501
"""Rule 3, the structural half: no path to orders, no stored model output in a prompt, one network door."""

from __future__ import annotations

import ast
import pathlib
import re

from fortitude_agent.domain import UntrustedItem
from fortitude_agent.facts import FactsBundle
from fortitude_agent.prompts import build_prompt
from fortitude_agent.scenario import NOW, good_reply, make, reply_of
from fortitude_agent.scheduler import event_slots

PKG = pathlib.Path(__file__).resolve().parents[1] / "fortitude_agent"
MODULES = sorted(p for p in PKG.rglob("*.py") if "__pycache__" not in p.parts)

BANNED_REPOS = {"fortitude_core.repos.ai_calls", "fortitude_core.repos.agent_actions"}
NETWORK = {
    "httpx",
    "requests",
    "urllib",
    "urllib3",
    "aiohttp",
    "socket",
    "http",
    "websockets",
    "ftplib",
    "smtplib",
}
EXEC = {
    "subprocess",
    "os.system",
    "pty",
    "multiprocessing",
    "ctypes",
    "sqlite3",
    "psycopg",
    "sqlalchemy",
}


def _imports(path: pathlib.Path) -> set[str]:
    out: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            out.update(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            out.add(node.module)
            out.update(f"{node.module}.{a.name}" for a in node.names)
    return out


def test_no_module_imports_the_stored_model_output_repositories() -> None:
    for path in MODULES:
        assert not (_imports(path) & BANNED_REPOS), path.name


def test_no_module_reaches_orders_execution_or_the_engine_at_all() -> None:
    for path in MODULES:
        for name in _imports(path):
            assert not name.startswith(("fortitude_engine", "fortitude_api")), (
                path.name,
                name,
            )


def test_only_the_transport_opens_a_network_connection() -> None:
    for path in MODULES:
        roots = {n.split(".")[0] for n in _imports(path)}
        if path.name == "transport.py":
            continue
        if path.name == "bridge.py":
            # The model bridge accepts loopback requests through uvicorn and opens
            # nothing itself: its calls go out through transport.py.
            assert roots & (NETWORK | {"uvicorn"}) <= {"uvicorn"}, roots
            continue
        assert not roots & (NETWORK | {"uvicorn"}), (path.name, roots & NETWORK)


STORE = PKG / "store"


def test_nothing_in_the_service_can_run_code_or_sql() -> None:
    """Only the Postgres adapters under ``store/`` hold a database driver, and only psycopg."""
    for path in MODULES:
        roots = {n.split(".")[0] for n in _imports(path)}
        banned = {"subprocess", "ctypes", "pty", "multiprocessing", "sqlite3", "sqlalchemy"}
        if STORE not in path.parents:
            banned.add("psycopg")
        assert not roots & banned, path.name
        text = path.read_text(encoding="utf-8")
        assert not re.search(r"\b(eval|exec)\(", text), path.name
        assert "os.system" not in text and "__import__" not in text, path.name


def test_agent_never_names_an_order_path() -> None:
    """Strings the order path is made of: none appear in this service."""
    pattern = re.compile(
        r"place_order|send_order|create_order|submit_order|/v2/orders|status\s*=\s*['\"](approved|sent)",
        re.I,
    )
    for path in MODULES:
        assert not pattern.search(path.read_text(encoding="utf-8")), path.name


def test_the_card_store_port_can_only_insert_proposed() -> None:
    import pytest

    sc = make()
    with pytest.raises(ValueError, match="only insert status 'proposed'"):
        sc.cards.insert_proposed({"status": "approved", "body": {}})


def test_prompt_is_a_pure_function_of_facts_and_screened_input() -> None:
    facts = FactsBundle("trigger", NOW, ("XAUTUSD",), True)
    items = (UntrustedItem("headline", "Fed meets Wednesday", "wire"),)
    first = build_prompt("trigger_decision", facts, items)
    second = build_prompt("trigger_decision", facts, items)
    assert first == second


async def test_nothing_the_model_wrote_reaches_a_later_prompt() -> None:
    """Plant a canary in a stored model reply; no later prompt contains it."""
    canary = "CANARY-7f3a-model-wrote-this"
    reply = good_reply()
    reply["proposal"]["thesis"] = f"{canary} gold event position with a defined stop and exit."
    reply["outcomes"][0]["description"] = f"{canary} tone stays firm and gold may soften."
    sc = make(replies=[reply_of(reply), reply_of({"action": "nothing"}), reply_of(good_reply())])
    result = await sc.runner.run_event_slot(sc.agent, event_slots("agent-1", sc.event, sc.cfg)[0])
    assert result is not None and result.card_id is not None
    assert canary in str(sc.cards.rows[result.card_id])  # it was stored (audit and display)
    assert canary in str(sc.recorder.calls[-1].output)  # and recorded in ai_calls
    sc.market.before["XAUTUSD"] = sc.market.prices["XAUTUSD"] / 2
    sc.clock.advance(minutes=15)
    await sc.runner.run_recheck(sc.agent)  # a later prompt, with that card open
    sc.clock.advance(minutes=75)
    await sc.runner.run_event_slot(sc.agent, event_slots("agent-1", sc.event, sc.cfg)[1])
    later = [str(r.messages) + r.system for r in sc.transport.seen[1:]]
    assert later and not any(canary in text for text in later)


def test_open_cards_in_facts_carry_no_free_text() -> None:
    from decimal import Decimal

    from fortitude_agent.domain import OpenCard

    card = OpenCard("c1", "XAUTUSD", "long", "proposed", NOW, NOW, Decimal(1), Decimal(1))
    d = FactsBundle("trigger", NOW, ("XAUTUSD",), True, open_cards=(card,)).to_prompt_dict()
    assert set(d["open_cards"][0]) == {"id", "instrument", "side", "status"}


def test_links_are_not_fetched_here() -> None:
    """The agent takes no URLs. If one is ever added it must go through safe_fetch."""
    for path in MODULES:
        text = path.read_text(encoding="utf-8")
        if path.name == "config.py":
            continue
        assert "http://" not in text and "https://" not in text, path.name


# ---- the Postgres adapters must not become a way in (rule 3) ----------------
def test_nothing_that_touches_the_model_can_import_the_store() -> None:
    """The store is imported by one wiring entry point and by nothing on the model's path.

    Prompt builders, tools, the gateway, the transport, the screen and the wording
    checks are the model path. If any of them could import the adapters it could
    reach ``ai_calls`` or ``agent_actions``, which hold what the model wrote.
    """
    for path in MODULES:
        if STORE in path.parents or path.name in ("wiring.py", "__main__.py"):
            continue
        for name in _imports(path):
            assert not name.startswith("fortitude_agent.store"), (path.name, name)
    # ...and the adapters do not reach back into the model path.
    model_path = (
        "fortitude_agent.prompts",
        "fortitude_agent.tools",
        "fortitude_agent.gateway",
        "fortitude_agent.transport",
        "fortitude_agent.facts",
    )
    for path in STORE.rglob("*.py"):
        for name in _imports(path):
            assert not name.startswith(model_path), (path.name, name)


def test_store_sql_is_fixed_text_never_built_from_a_value() -> None:
    sql_words = re.compile(r"(select|insert|update|delete)", re.I)
    for path in STORE.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.JoinedStr):
                text_parts = "".join(
                    v.value
                    for v in node.values
                    if isinstance(v, ast.Constant) and isinstance(v.value, str)
                )
                assert not sql_words.search(text_parts), (path.name, node.lineno)
            is_format = (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "format"
                and isinstance(node.func.value, ast.Constant)
            )
            if is_format:
                assert not sql_words.search(str(node.func.value.value)), (path.name, node.lineno)  # type: ignore[attr-defined]


def test_store_never_reads_what_the_model_wrote() -> None:
    """``ai_calls`` is written and never selected; ``agent_actions`` text is never read back."""
    reads = re.compile(r"from\s+(ai_calls|agent_actions|event_cards|research_answers)", re.I)
    for path in STORE.rglob("*.py"):
        assert not reads.search(path.read_text(encoding="utf-8")), path.name
    assert "select" not in (STORE / "calls.py").read_text(encoding="utf-8").lower().replace(
        "no ``select``", ""
    ).replace("never selected", "")


def test_only_the_cost_writer_is_built_on_a_system_connection() -> None:
    users = {p.name for p in MODULES if "SystemCostWriter" in p.read_text(encoding="utf-8")}
    assert users == {"spend.py", "wiring.py"}
