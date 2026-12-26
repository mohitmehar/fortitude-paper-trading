"""The supervisor's one promise: a component can die without taking the rest down."""

from __future__ import annotations

import asyncio

import pytest

from fortitude_engine.supervisor import Component, Supervisor


async def no_wait(_seconds: float) -> None:
    await asyncio.sleep(0)


async def _until(predicate: object, within: float = 2.0) -> None:
    deadline = asyncio.get_running_loop().time() + within
    while not predicate():  # type: ignore[operator]
        assert asyncio.get_running_loop().time() < deadline, "condition never became true"
        await asyncio.sleep(0.005)


async def test_one_component_failing_does_not_stop_the_others() -> None:
    ticks = {"steady": 0, "flaky": 0}

    async def steady(stop: asyncio.Event) -> None:
        while not stop.is_set():
            ticks["steady"] += 1
            await asyncio.sleep(0.005)

    async def flaky(stop: asyncio.Event) -> None:
        ticks["flaky"] += 1
        raise RuntimeError("the venue said no")

    sup = Supervisor([Component("steady", steady), Component("flaky", flaky)], sleep=no_wait)
    stop = asyncio.Event()
    task = asyncio.create_task(sup.run(stop))
    await _until(lambda: ticks["flaky"] >= 3)  # it keeps being restarted
    steady_before = ticks["steady"]
    await _until(lambda: ticks["steady"] > steady_before + 3)  # and the other never noticed

    status = sup.status["flaky"]
    assert status.restarts >= 2
    assert status.last_error == "RuntimeError: the venue said no"  # it says why
    assert sup.status["steady"].restarts == 0 and sup.status["steady"].state == "running"
    assert sup.healthy()["steady"] is True

    stop.set()
    await task
    assert {s.state for s in sup.status.values()} == {"stopped"}


async def test_a_component_that_returns_early_is_treated_as_a_failure() -> None:
    runs = 0

    async def quits(stop: asyncio.Event) -> None:
        nonlocal runs
        runs += 1

    sup = Supervisor([Component("quits", quits)], sleep=no_wait)
    stop = asyncio.Event()
    task = asyncio.create_task(sup.run(stop))
    await _until(lambda: runs >= 3)
    assert "returned while the engine was still running" in (sup.status["quits"].last_error or "")
    stop.set()
    await task


async def test_backoff_doubles_up_to_the_cap() -> None:
    waits: list[float] = []

    async def record(seconds: float) -> None:
        waits.append(seconds)
        await asyncio.sleep(0)

    async def always_fails(stop: asyncio.Event) -> None:
        raise ValueError("no")

    sup = Supervisor([Component("a", always_fails)], min_backoff=1.0, max_backoff=8.0, sleep=record)
    stop = asyncio.Event()
    task = asyncio.create_task(sup.run(stop))
    await _until(lambda: len(waits) >= 6)
    stop.set()
    await task
    # Jitter is +-20%, so compare to the nominal ladder 1, 2, 4, 8, 8, 8.
    for got, nominal in zip(waits, [1, 2, 4, 8, 8, 8], strict=False):
        assert nominal * 0.8 <= got <= nominal * 1.2


async def test_a_component_can_set_its_own_shorter_cap() -> None:
    """The stop watcher never backs off for a minute: a stop that waits is not a stop."""
    waits: list[float] = []

    async def record(seconds: float) -> None:
        waits.append(seconds)
        await asyncio.sleep(0)

    async def always_fails(stop: asyncio.Event) -> None:
        raise ValueError("no")

    sup = Supervisor(
        [Component("watcher", always_fails, max_backoff=2.0)],
        min_backoff=1.0,
        max_backoff=60.0,
        sleep=record,
    )
    stop = asyncio.Event()
    task = asyncio.create_task(sup.run(stop))
    await _until(lambda: len(waits) >= 5)
    stop.set()
    await task
    assert max(waits) <= 2.0 * 1.2


def test_component_names_must_be_unique() -> None:
    async def body(stop: asyncio.Event) -> None: ...

    with pytest.raises(ValueError, match="unique"):
        Supervisor([Component("x", body), Component("x", body)])
