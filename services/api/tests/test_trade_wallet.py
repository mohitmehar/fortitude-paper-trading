"""The real wallet behind the paper-account reset: it reports and closes what is open."""

from __future__ import annotations

from uuid import UUID, uuid4

import pytest

from fortitude_api.wallet import NullWallet, ResetBlocked, TradeWallet
from fortitude_engine.trading.models import ResetBlocked as EngineBlocked
from fortitude_engine.trading.models import ResetOutcome, ResetPreviewView

USER = UUID(int=1)


class FakeOps:
    def __init__(self) -> None:
        self.reset_with: list[tuple[UUID, int]] = []
        self.blocked: EngineBlocked | None = None

    async def preview_reset(self, user_id: UUID) -> ResetPreviewView:
        return ResetPreviewView(positions=(("Gold", -4_200), ("Oil", 9_900)))

    async def reset_account(self, user_id: UUID, starting_paise: int) -> ResetOutcome:
        if self.blocked is not None:
            raise self.blocked
        self.reset_with.append((user_id, starting_paise))
        return ResetOutcome(positions_closed=2, result_paise=5_700)


async def test_the_preview_lists_the_positions_and_their_rupee_result() -> None:
    preview = await TradeWallet(FakeOps()).preview_reset(USER)
    assert [(p.label, p.result_paise) for p in preview.positions] == [
        ("Gold", -4_200),
        ("Oil", 9_900),
    ]
    assert preview.result_paise == 5_700 and preview.blocked is None


async def test_a_reset_reports_how_many_it_closed_instead_of_zero() -> None:
    ops = FakeOps()
    result = await TradeWallet(ops).reset_wallet(USER, 2_500_000)
    assert (result.positions_closed, result.result_paise) == (2, 5_700)
    assert ops.reset_with == [(USER, 2_500_000)]


async def test_a_blocked_reset_surfaces_as_the_apis_own_blocked_error() -> None:
    ops = FakeOps()
    ops.blocked = EngineBlocked("stale_price", 41)
    with pytest.raises(ResetBlocked) as err:
        await TradeWallet(ops).reset_wallet(uuid4(), 2_500_000)
    assert err.value.reason == "stale_price" and err.value.price_age_seconds == 41


async def test_the_null_wallet_is_what_it_was_so_the_difference_is_the_wiring() -> None:
    assert (await NullWallet().preview_reset(USER)).positions == ()


def test_the_production_context_uses_the_real_wallet() -> None:
    import inspect

    from fortitude_api import main

    source = inspect.getsource(main.build_real_ctx)
    assert "TradeWallet(" in source and "NullWallet" not in source
