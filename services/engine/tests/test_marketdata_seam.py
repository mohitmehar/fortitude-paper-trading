"""The ingest reaches the venue through the seam, and only through it.

The market-data jobs needed something Module 1 had not built: a way to get a
``VenueMarketData`` without naming ``DeltaMarketData``. The answer is
``fortitude_core.venues.factory``, and ``.importlinter`` now carries **one**
named exemption so a chain through the factory does not read as a chain to the
adapter:

    fortitude_core.venues.factory -> fortitude_core.venues.delta.market_data

An exemption is only as good as its edges, so this file is about how narrow it
is. The synthetic repository below is the shape of the real one - a core with a
seam and a factory, and a service that imports one or the other - which is how
``tests/guards/test_guards_catch_violation.py`` tests the contracts too: a test
that planted a rogue module in the real tree would have to mutate the tree it
is measuring.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[3]

CONTRACT = "Nothing outside fortitude_core.venues imports a concrete venue adapter"


def run(command: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603
        command, cwd=cwd, capture_output=True, text=True, check=False
    )


@pytest.fixture(scope="module")
def lint_imports() -> str:
    scripts = Path(sys.executable).parent
    for candidate in ("lint-imports.exe", "lint-imports"):
        path = scripts / candidate
        if path.exists():
            return str(path)
    found = shutil.which("lint-imports")
    if found is None:
        pytest.skip("lint-imports is not on PATH; run `uv sync --all-packages`")
    return found


def plant(root: Path, *, service_imports: str) -> None:
    """A miniature of the real import graph, with the real exemption."""
    core = root / "fortitude_core"
    (core / "venues" / "delta").mkdir(parents=True)
    (core / "__init__.py").write_text("", encoding="utf-8")
    (core / "venues" / "__init__.py").write_text("", encoding="utf-8")
    (core / "venues" / "base.py").write_text("class VenueMarketData:\n    pass\n", encoding="utf-8")
    (core / "venues" / "delta" / "__init__.py").write_text("", encoding="utf-8")
    (core / "venues" / "delta" / "market_data.py").write_text(
        "class DeltaMarketData:\n    pass\n", encoding="utf-8"
    )
    (core / "venues" / "factory.py").write_text(
        "from fortitude_core.venues.delta.market_data import DeltaMarketData\n\n"
        "def open_market_data():\n    return DeltaMarketData()\n",
        encoding="utf-8",
    )

    engine = root / "fortitude_engine"
    engine.mkdir()
    (engine / "__init__.py").write_text("", encoding="utf-8")
    (engine / "marketdata.py").write_text(service_imports, encoding="utf-8")

    (root / ".importlinter").write_text(
        textwrap.dedent(
            f"""\
            [importlinter]
            root_packages =
                fortitude_core
                fortitude_engine

            [importlinter:contract:concrete-adapters-are-private-to-the-seam]
            name = {CONTRACT}
            type = forbidden
            source_modules =
                fortitude_engine
            forbidden_modules =
                fortitude_core.venues.delta
            ignore_imports =
                fortitude_core.venues.factory -> fortitude_core.venues.delta.market_data
            """
        ),
        encoding="utf-8",
    )


class TestTheExemptionIsOneEdgeWide:
    def test_importing_the_factory_is_allowed(self, lint_imports: str, tmp_path: Path) -> None:
        """Which is the point: the seam owns construction, so a job body can
        ask it for a feed."""
        plant(
            tmp_path, service_imports="from fortitude_core.venues.factory import open_market_data\n"
        )
        result = run([lint_imports], cwd=tmp_path)
        assert result.returncode == 0, f"{result.stdout}\n{result.stderr}"

    def test_importing_the_adapter_directly_still_fails(
        self, lint_imports: str, tmp_path: Path
    ) -> None:
        """The rule the exemption must not have relaxed."""
        plant(
            tmp_path,
            service_imports=(
                "from fortitude_core.venues.delta.market_data import DeltaMarketData\n"
            ),
        )
        result = run([lint_imports], cwd=tmp_path)
        assert result.returncode == 1, (
            f"a service reached the adapter and the contract let it:\n{result.stdout}"
        )
        assert CONTRACT in result.stdout

    def test_reaching_the_adapter_through_any_other_module_still_fails(
        self, lint_imports: str, tmp_path: Path
    ) -> None:
        """The failure mode an ``allow_indirect_imports = True`` would have
        opened: a one-line helper beside the factory, and the chain is
        invisible again."""
        plant(
            tmp_path,
            service_imports="from fortitude_core.venues.convenience import feed  # noqa\n",
        )
        (tmp_path / "fortitude_core" / "venues" / "convenience.py").write_text(
            "from fortitude_core.venues.delta.market_data import DeltaMarketData\n\n"
            "feed = DeltaMarketData\n",
            encoding="utf-8",
        )
        result = run([lint_imports], cwd=tmp_path)
        assert result.returncode == 1, (
            f"a second route to the adapter was allowed:\n{result.stdout}"
        )


class TestTheRealRepo:
    def test_every_contract_is_still_kept(self, lint_imports: str) -> None:
        """Including with the ingest and its factory import in the tree."""
        result = run([lint_imports], cwd=REPO_ROOT)
        assert result.returncode == 0, f"{result.stdout}\n{result.stderr}"
        assert CONTRACT in result.stdout, "the contract was not checked at all"

    def test_the_ingest_imports_the_factory_and_not_an_adapter(self) -> None:
        """A grep, deliberately, as well as the contract: the import-linter
        exemption is the one place where a reader has to take something on
        trust, so the thing it exempts is pinned here in plain text."""
        marketdata = REPO_ROOT / "services" / "engine" / "fortitude_engine" / "marketdata"
        imports = [
            line.strip()
            for path in marketdata.glob("*.py")
            for line in path.read_text(encoding="utf-8").splitlines()
            if line.strip().startswith(("import ", "from "))
        ]
        blob = "\n".join(imports)

        assert "fortitude_core.venues.factory" in blob
        # Prose may name the adapter - these modules' docstrings explain at
        # length why they cannot import it. An import statement may not.
        for forbidden in ("venues.delta", "venues.binance", "httpx", "websockets"):
            assert forbidden not in blob, forbidden
