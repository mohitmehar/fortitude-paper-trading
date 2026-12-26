"""The engine's HTTP surface.

Deliberately small for now: a health check, and spec validation, which the web
app calls as the trader edits so the read-back card can show problems and
warnings before anything runs.

It also serves the trade bridge (``POST /internal/trade/<method>``): the api
sends every call that needs a trader's live paper session here, so the venue has
one owner (:mod:`fortitude_engine.trading.bridge`). That route wants
``ENGINE_BRIDGE_TOKEN``; nothing else here is authenticated, because the process
listens on 127.0.0.1 only and is never exposed to the browser or the internet.
"""

from __future__ import annotations

from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from fortitude_engine import __version__
from fortitude_engine.costs.perps import DEFAULT_RATE_CARDS, all_cards_verified
from fortitude_engine.spec import validate_spec
from fortitude_engine.supervisor import current
from fortitude_engine.trading import bridge

app = FastAPI(
    title="Fortitude engine",
    version=__version__,
    summary="Perpetual-futures strategy validation, indicators, costs, backtests and paper runs.",
)


class VenueRates(BaseModel):
    venue: str
    effective_from: str
    verified: bool


class HealthResponse(BaseModel):
    status: str
    engine_version: str
    rates_verified: bool
    venues: list[VenueRates]


class Healthz(BaseModel):
    ok: bool


class Readyz(BaseModel):
    ok: bool
    checks: dict[str, bool]


@app.get("/healthz", response_model=Healthz)
def healthz() -> Healthz:
    """Is the process alive? Every service answers this, on the same path.

    Deliberately cheap: systemd's watchdog and the CloudWatch agent both poll
    it, so it touches nothing.
    """
    return Healthz(ok=True)


@app.get("/readyz", response_model=Readyz)
def readyz() -> Readyz:
    """Can the engine do its job?

    Ready means every supervised component is running. A component that is
    backing off after a failure makes the engine not ready, with that component
    named, so a stop watcher that has died is visible from outside rather than
    only in the log. A process with no supervisor (the tests, or the HTTP
    surface on its own) has no components to be unready for.
    """
    supervisor = current()
    checks: dict[str, bool] = supervisor.healthy() if supervisor is not None else {}
    return Readyz(ok=all(checks.values()), checks=checks)


@app.get("/health", response_model=HealthResponse)
def health() -> HealthResponse:
    """Liveness, plus whether the fee rates can be trusted.

    `rates_verified` is surfaced here because a backtest run against placeholder
    fees is a result nobody should act on, and that fact should be visible
    without reading the source.
    """
    return HealthResponse(
        status="ok",
        engine_version=__version__,
        rates_verified=all_cards_verified(),
        venues=[
            VenueRates(
                venue=card.venue.value,
                effective_from=card.effective_from.isoformat(),
                verified=card.verified,
            )
            for card in DEFAULT_RATE_CARDS.values()
        ],
    )


class ValidateRequest(BaseModel):
    spec: dict[str, Any] = Field(description="A strategy spec, as the assistant produced it.")


class ProblemModel(BaseModel):
    path: str
    message: str


class ValidateResponse(BaseModel):
    valid: bool
    runnable: bool
    problems: list[ProblemModel]
    warnings: list[ProblemModel]
    unconfirmed_assumptions: list[str]


@app.post("/spec/validate", response_model=ValidateResponse)
def validate(request: ValidateRequest) -> ValidateResponse:
    """Check a spec without running it.

    `valid` means well formed and coherent. `runnable` additionally requires
    every assumption to be confirmed. `warnings` are things the trader may
    legitimately choose - ignoring funding, running 50x - that the card must
    show in amber rather than block.
    """
    result = validate_spec(request.spec)

    return ValidateResponse(
        valid=result.is_valid,
        runnable=result.is_runnable,
        problems=[ProblemModel(path=p.path, message=p.message) for p in result.problems],
        warnings=[ProblemModel(path=w.path, message=w.message) for w in result.warnings],
        unconfirmed_assumptions=result.unconfirmed_assumptions,
    )


@app.post(f"{bridge.BRIDGE_PATH}/{{method}}", include_in_schema=False)
async def trade_bridge(method: str, request: Request) -> JSONResponse:
    """One trade call from the api, run on this process's paper venue.

    401 without the shared token, 503 when this process has no trade service
    (the HTTP surface on its own, or a token never configured).
    """
    service, token = bridge.configured()
    if service is None or token is None:
        return JSONResponse({"error": "bridge_off"}, status_code=503)
    if not bridge.authorised(request.headers.get("authorization"), token):
        return JSONResponse({"error": "unauthorised"}, status_code=401)
    try:
        body = await request.json()
    except ValueError:
        return JSONResponse({"error": "bad_request"}, status_code=422)
    if not isinstance(body, dict):
        return JSONResponse({"error": "bad_request"}, status_code=422)
    reply = await bridge.answer(service, method, body)
    return JSONResponse(reply.body, status_code=reply.status)
