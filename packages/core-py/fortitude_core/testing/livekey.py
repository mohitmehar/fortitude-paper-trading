"""Is there a real model key available, wherever it happens to live?

The live tests used to ask `os.environ` alone. Every service reads `.env`
merged over the environment, so a developer who had put `ANTHROPIC_API_KEY`
in `.env` — which is what `docs/OWNER-SETUP.md` tells them to do — would set it
correctly, watch the tests skip anyway, and reasonably conclude the key was
wrong. It happened here.

So this asks the same question the services ask, in the same order: the real
environment wins, and `.env` fills in behind it.
"""

from __future__ import annotations

import os
from pathlib import Path

from fortitude_core.config import read_dotenv

REPO = Path(__file__).resolve().parents[4]


def live_key() -> str:
    """The Anthropic key, or an empty string when there is none to use."""
    source = {**read_dotenv(REPO / ".env"), **os.environ}
    value = source.get("ANTHROPIC_API_KEY", "").strip()
    # A placeholder is not a key. `.env.example` ships one, and a half-filled
    # `.env` is the likeliest thing to be sitting there.
    if not value or value.startswith("your-") or "change" in value.lower():
        return ""
    return value
