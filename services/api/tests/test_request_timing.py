"""Every response says how long the api took (finding 9)."""

from __future__ import annotations

import re

from api_helpers import World


async def test_a_response_carries_its_server_timing(world: World) -> None:
    reply = await world.client.get("/healthz")
    assert reply.status_code == 200
    assert re.fullmatch(r"app;dur=\d+\.\d", reply.headers["server-timing"])
