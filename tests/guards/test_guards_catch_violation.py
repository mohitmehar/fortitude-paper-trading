"""The guards are tested, not trusted.

F1's gate. A check that silently stops catching things is worse than no check at
all, because the green tick keeps being believed. So for each guard this plants
a violation in a temporary tree, asserts the guard fails on it, and asserts the
same guard passes on the clean tree next door.

Guards covered:

- ``scripts/check_no_order_calls.sh``   R1/R2, the grep half
- ``lint-imports`` + ``.importlinter``  R1/R3/R4, the import half
- ``scripts/check_no_float_money.py``   R10, no float in the money path
- ``scripts/check_licences.py``         R17, every port has a notice

This file is named ``*guard*.py`` on purpose: that is the exemption
``check_no_order_calls.sh`` grants, so the forbidden strings quoted below do not
make the repo fail its own check.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = REPO_ROOT / "scripts"

# Built by joining, so this source line is not itself one of the patterns.
FORBIDDEN_PATH = "/v2/" + "orders"


def run(cmd: list[str], cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603
        cmd, cwd=cwd, capture_output=True, text=True, timeout=300, check=False
    )


@pytest.fixture(scope="module")
def sh() -> str:
    found = shutil.which("sh") or shutil.which("bash")
    if found is None:
        pytest.skip("needs a POSIX shell (sh or bash) to run the grep guard")
    return found


@pytest.fixture(scope="module")
def lint_imports() -> str:
    """The console script, not ``python -m``.

    ``python -m importlinter.cli`` exits 0 printing nothing, which would make
    every assertion below a false pass. The entry point is what CI calls, so it
    is what this tests.
    """
    scripts = Path(sys.executable).parent
    for candidate in ("lint-imports.exe", "lint-imports"):
        path = scripts / candidate
        if path.exists():
            return str(path)
    found = shutil.which("lint-imports")
    if found is None:
        pytest.skip("lint-imports is not on PATH; run `uv sync --all-packages`")
    return found


class TestNoOrderCallsGuard:
    """The venue seam: a private endpoint or a signing header belongs nowhere."""

    def test_the_real_repo_passes(self, sh: str) -> None:
        result = run([sh, str(SCRIPTS / "check_no_order_calls.sh"), str(REPO_ROOT)])
        assert result.returncode == 0, f"the repo itself breaks R1:\n{result.stdout}"

    def test_a_planted_private_endpoint_fails(self, sh: str, tmp_path: Path) -> None:
        service = tmp_path / "services" / "api" / "fortitude_api"
        service.mkdir(parents=True)
        (service / "rogue.py").write_text(
            f'import httpx\n\nasync def place():\n    await httpx.post("{FORBIDDEN_PATH}")\n',
            encoding="utf-8",
        )

        result = run([sh, str(SCRIPTS / "check_no_order_calls.sh"), str(tmp_path)])

        assert result.returncode == 1, "the guard let a Delta order path through"
        assert "rogue.py" in result.stdout

    def test_a_planted_kms_decrypt_fails(self, sh: str, tmp_path: Path) -> None:
        pkg = tmp_path / "packages" / "core-py" / "fortitude_core"
        pkg.mkdir(parents=True)
        (pkg / "rogue.py").write_text(
            "import boto3\n\ndef unwrap(blob: bytes) -> bytes:\n"
            '    return boto3.client("kms").decrypt(CiphertextBlob=blob)["Plaintext"]\n',
            encoding="utf-8",
        )

        result = run([sh, str(SCRIPTS / "check_no_order_calls.sh"), str(tmp_path)])

        assert result.returncode == 1, "the guard let a KMS decrypt through"

    def test_the_signers_old_exemption_is_gone(self, sh: str, tmp_path: Path) -> None:
        """The pivot made this rule absolute.

        ``services/signer/`` used to be exempt, because exactly one process was
        allowed to hold a key and sign a request. Paper trading has no key, so
        re-creating that directory must not re-create the hole.
        """
        signer = tmp_path / "services" / "signer" / "fortitude_signer"
        signer.mkdir(parents=True)
        (signer / "delta_private.py").write_text(
            f'PATH = "{FORBIDDEN_PATH}"\nHEADER = "api-key"\n', encoding="utf-8"
        )

        result = run([sh, str(SCRIPTS / "check_no_order_calls.sh"), str(tmp_path)])

        assert result.returncode == 1, (
            "services/signer/ is still exempt; nothing may sign a venue request now"
        )
        assert "delta_private.py" in result.stdout

    def test_the_venue_seam_is_not_exempt_either(self, sh: str, tmp_path: Path) -> None:
        """``fortitude_core.venues`` reads public endpoints. That is the whole deal."""
        venues = tmp_path / "packages" / "core-py" / "fortitude_core" / "venues"
        venues.mkdir(parents=True)
        (venues / "rogue.py").write_text(f'PATH = "{FORBIDDEN_PATH}"\n', encoding="utf-8")

        result = run([sh, str(SCRIPTS / "check_no_order_calls.sh"), str(tmp_path)])

        assert result.returncode == 1, "the seam may read public endpoints only"


class TestImportLinterContracts:
    """Rule 3 and the venue seam: the import graph, not just the strings."""

    def test_the_real_repo_passes(self, lint_imports: str) -> None:
        result = run([lint_imports], cwd=REPO_ROOT)
        assert result.returncode == 0, (
            f"the repo itself breaks an import contract:\n{result.stdout}\n{result.stderr}"
        )

    def test_the_contracts_are_actually_being_checked(self, lint_imports: str) -> None:
        """A clean run and a no-op run both exit 0; only the output tells them apart.

        Named contracts rather than a count, so that deleting one is a test
        failure instead of a silent loss of cover.
        """
        result = run([lint_imports], cwd=REPO_ROOT)
        for name in (
            "Only fortitude_core.venues may hold a venue HTTP or WebSocket client",
            "Nothing outside fortitude_core.venues imports a concrete venue adapter",
            "Model gateway and agent never reach orders or execution",
        ):
            assert name in result.stdout, (
                f"import-linter did not check {name!r}:\n{result.stdout}\n{result.stderr}"
            )

    def test_a_planted_forbidden_import_fails(self, lint_imports: str, tmp_path: Path) -> None:
        """A tiny stand-in for the real contract: the api must not reach a venue."""
        for name, body in (
            ("fortitude_core", "VENUE = 'talks to the venue'\n"),
            ("fortitude_api", "from fortitude_core import VENUE  # the violation\n"),
        ):
            package = tmp_path / name
            package.mkdir()
            (package / "__init__.py").write_text(body, encoding="utf-8")

        (tmp_path / ".importlinter").write_text(
            textwrap.dedent(
                """\
                [importlinter]
                root_packages =
                    fortitude_api
                    fortitude_core

                [importlinter:contract:venues-are-private]
                name = Nothing outside the seam imports a concrete venue adapter
                type = forbidden
                source_modules =
                    fortitude_api
                forbidden_modules =
                    fortitude_core
                """
            ),
            encoding="utf-8",
        )

        result = run([lint_imports], cwd=tmp_path)

        assert result.returncode != 0, (
            f"import-linter let fortitude_api reach the venue:\n{result.stdout}\n{result.stderr}"
        )
        # import-linter reports the contract's `name`, not its id.
        output = result.stdout + result.stderr
        assert "Nothing outside the seam imports a concrete venue adapter" in output
        assert "fortitude_api is not allowed to import fortitude_core" in output


class TestNoFloatInTheMoneyPath:
    """R10: a float in the sizing path makes "most you can lose" nearly right."""

    def test_the_real_repo_passes(self) -> None:
        result = run([sys.executable, str(SCRIPTS / "check_no_float_money.py")])
        assert result.returncode == 0, f"the repo itself breaks R10:\n{result.stdout}"

    def test_a_planted_float_fails(self, tmp_path: Path) -> None:
        risk = tmp_path / "services" / "engine" / "fortitude_engine" / "risk"
        risk.mkdir(parents=True)
        (risk / "sizing.py").write_text(
            "def contracts(loss_paise: int) -> float:\n    return loss_paise * 0.5\n",
            encoding="utf-8",
        )

        result = run(
            [sys.executable, str(SCRIPTS / "check_no_float_money.py"), "--root", str(tmp_path)]
        )

        assert result.returncode == 1, "the guard let a float into the money path"
        assert "float annotation" in result.stdout
        assert "float literal" in result.stdout

    def test_a_marked_line_is_allowed(self, tmp_path: Path) -> None:
        """Timeouts and ratios are not money; the marker has to work."""
        risk = tmp_path / "services" / "engine" / "fortitude_engine" / "risk"
        risk.mkdir(parents=True)
        (risk / "timeouts.py").write_text(
            "TIMEOUT = 2.5  # allow-float: a socket timeout in seconds, not money\n",
            encoding="utf-8",
        )

        result = run(
            [sys.executable, str(SCRIPTS / "check_no_float_money.py"), "--root", str(tmp_path)]
        )

        assert result.returncode == 0, f"the marker did not exempt the line:\n{result.stdout}"


class TestLicenceGuard:
    """R17: a ported file without a notice is a licence breach, not a style nit."""

    def test_the_real_repo_passes(self) -> None:
        result = run([sys.executable, str(SCRIPTS / "check_licences.py")])
        assert result.returncode == 0, f"the repo itself breaks R17:\n{result.stdout}"

    def test_a_port_without_a_notice_fails(self, tmp_path: Path) -> None:
        notices = tmp_path / "THIRD_PARTY_NOTICES.md"
        notices.write_text("# Third-party notices\n", encoding="utf-8")
        (tmp_path / "ported.py").write_text(
            "# Ported from someone/somerepo@abc1234 (MIT). Modified.\n\nVALUE = 1\n",
            encoding="utf-8",
        )

        result = run([sys.executable, str(SCRIPTS / "check_licences.py"), "--root", str(tmp_path)])

        assert result.returncode == 1, "a port with no notice entry was allowed"
        assert "someone/somerepo" in result.stdout

    def test_a_port_under_a_forbidden_licence_fails(self, tmp_path: Path) -> None:
        (tmp_path / "ported.py").write_text(
            "# Ported from someone/gplrepo@abc1234 (GPL-3.0). Modified.\n\nVALUE = 1\n",
            encoding="utf-8",
        )

        result = run([sys.executable, str(SCRIPTS / "check_licences.py"), "--root", str(tmp_path)])

        assert result.returncode == 1, "GPL code was allowed to be copied in"
        assert "may not be copied" in result.stdout
