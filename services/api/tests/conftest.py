"""Make the sibling helper modules importable and expose their fixtures.

pytest runs with ``--import-mode=importlib`` and every service has a ``tests``
directory, so helpers are imported by a unique module name rather than as a
package.
"""

from __future__ import annotations

import sys
from collections.abc import Iterator
from pathlib import Path

import pytest
import structlog

sys.path.insert(0, str(Path(__file__).parent))

from api_helpers import admin_id, world  # noqa: F401


@pytest.fixture(autouse=True)
def _fresh_structlog() -> Iterator[None]:
    """Other suites call ``configure_logging`` and leave it bound to a captured
    stdout that has since been closed. Start each api test from structlog's
    defaults so a log line cannot raise "I/O operation on closed file"."""
    structlog.reset_defaults()
    yield
    structlog.reset_defaults()
