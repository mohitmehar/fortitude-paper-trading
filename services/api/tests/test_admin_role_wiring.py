"""The admin engine is the admin role, or the api does not start.

`build_real_ctx` used to read `admin_engine = get_engine(url) if url else
app_engine`. That looked like a harmless default and was not: the admin-only
tables (`service_heartbeats`, `fidelity_alerts`, the `access_log` reads) grant
nothing to `fortitude_app`, so an api wired that way answered every /admin
request with `permission denied for table ...` - a 500 whose message points at
the table rather than at the missing variable.

CI proved it. The end-to-end job set DATABASE_URL_APP, _SYSTEM and _MIGRATOR
and not _ADMIN, and the health panel died on `service_heartbeats`. Both halves
are pinned here: the wiring must refuse the fallback, and the job that exercises
the real api must supply the role.
"""

from __future__ import annotations

import inspect
import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]


def test_neither_service_falls_back_to_the_app_engine_for_admin() -> None:
    from fortitude_api import main
    from fortitude_worker import wiring

    for source in (
        inspect.getsource(main.build_real_ctx),
        inspect.getsource(wiring),
    ):
        assert "else app_engine" not in source


def test_the_api_refuses_to_build_without_the_admin_role() -> None:
    from fortitude_api import main

    source = inspect.getsource(main.build_real_ctx)
    assert "if not admin_url:" in source
    assert "DATABASE_URL_ADMIN is not set" in source


def test_the_end_to_end_job_gives_the_api_every_role_it_serves_with() -> None:
    """The job drives the real api, so a role it omits is a 500 at run time."""
    text = (REPO / ".github/workflows/ci.yml").read_text(encoding="utf-8")
    # The e2e job's env block: from `name: end to end` to the next job key.
    start = text.index("end to end")
    rest = text[start:]
    end = re.search(r"\n  [a-z][\w-]*:\n", rest)
    job = rest[: end.start()] if end else rest
    for var in ("DATABASE_URL_APP", "DATABASE_URL_ADMIN", "DATABASE_URL_SYSTEM"):
        assert f"{var}: postgresql://" in job, var
