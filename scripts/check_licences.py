"""R17, the licence half of the guards.

Two checks, both of which CI runs:

1. **Every ported file has a notice.** A file whose first lines carry
   ``# Ported from <owner/repo>@<sha> (<licence>). Modified.`` must have a
   matching entry in ``THIRD_PARTY_NOTICES.md``, and the licence it names must be
   one we are allowed to copy.

2. **Every dependency's licence is allowed.** Python through ``pip-licenses``,
   JavaScript through ``pnpm licenses list``. GPL, AGPL, SSPL, Commons Clause
   and unknown licences are denied; LGPL and MPL-2.0 pass only as dependencies,
   which is what this check sees them as.

   Handover 8.1 names ``license-checker`` for the JavaScript side. It does not
   work here: under pnpm's symlinked store it reports **one** package (our own
   workspace root) where ``pnpm licenses list`` reports all 194. pnpm's own
   command is used instead.

    # both checks; the dependency scan is skipped if its tools are absent
    python scripts/check_licences.py
    # a missing scanner is a failure; this is what CI uses
    python scripts/check_licences.py --strict

Exits 1 with a list of problems, 0 when clean.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from collections.abc import Iterable, Iterator
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
NOTICES = REPO_ROOT / "THIRD_PARTY_NOTICES.md"

# Handover 13.4. Copying or porting is allowed only from these.
PORTABLE_LICENCES = frozenset(
    {"MIT", "Apache-2.0", "BSD-2-Clause", "BSD-3-Clause", "0BSD", "ISC", "NCSA"}
)
# Allowed as an unmodified dependency, never copied into our files.
DEPENDENCY_ONLY_LICENCES = frozenset({"MPL-2.0", "LGPL-2.1", "LGPL-3.0", "LGPL-2.1-or-later"})

# Substrings that deny a dependency licence outright. Matched case-insensitively
# against the scanner's licence string, which is free text more often than not.
DENIED_SUBSTRINGS = (
    "gpl",  # GPL and AGPL; the LGPL/MPL allow-list below rescues the permitted ones
    "sspl",
    "commons clause",
    "fair-code",
    "proprietary",
    "unknown",
    "unlicensed",
)
# Rescued from the "gpl" substring above.
DEPENDENCY_ALLOW_SUBSTRINGS = ("lgpl", "mpl-2.0", "mozilla public license 2.0")

# Our own packages, which carry the repo's proprietary licence and are not
# third-party dependencies at all.
FIRST_PARTY_PREFIXES = ("fortitude",)

SKIP_DIRS = {
    ".git",
    ".venv",
    "node_modules",
    ".next",
    "__pycache__",
    ".mypy_cache",
    ".ruff_cache",
    ".pytest_cache",
    "archive",
    "generated",
    # Agent worktrees. Each is a full checkout with its own node_modules and
    # .venv, so without this the walk below covers the repo six times over.
    ".claude",
}

PORTED_HEADER = re.compile(
    r"^\s*(?:#|//)\s*Ported from\s+(?P<repo>[\w.\-]+/[\w.\-]+)@(?P<sha>[0-9a-fA-F]{7,40})\s*"
    r"\((?P<licence>[^)]+)\)\.",
)

SOURCE_SUFFIXES = {".py", ".ts", ".tsx", ".mts", ".mjs", ".js", ".sh", ".sql"}


def source_files(root: Path) -> Iterator[Path]:
    """Every source file under ``root``, with the skipped directories pruned.

    ``rglob`` enumerates the whole tree and filters afterwards, which means it
    still descends into ``node_modules`` and every agent worktree before
    discarding them. ``os.walk`` lets us drop those directories from the walk
    itself, which is the difference between seconds and minutes here.
    """
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        for name in filenames:
            path = Path(dirpath) / name
            if path.suffix in SOURCE_SUFFIXES:
                yield path


def ported_header(path: Path) -> re.Match[str] | None:
    """Read only the first few lines: the header has to be at the top of the file."""
    try:
        with path.open(encoding="utf-8") as handle:
            for _ in range(5):
                line = handle.readline()
                if not line:
                    return None
                match = PORTED_HEADER.match(line)
                if match:
                    return match
    except (OSError, UnicodeDecodeError):
        return None
    return None


def check_ported_files(root: Path) -> list[str]:
    problems: list[str] = []
    notices = NOTICES.read_text(encoding="utf-8") if NOTICES.exists() else ""
    if not notices:
        problems.append(f"{NOTICES.name} is missing; every port needs an entry in it.")

    for path in source_files(root):
        match = ported_header(path)
        if match is None:
            continue
        rel = path.relative_to(root).as_posix()
        repo, sha, licence = match["repo"], match["sha"], match["licence"].strip()

        if licence not in PORTABLE_LICENCES:
            allowed = ", ".join(sorted(PORTABLE_LICENCES))
            hint = (
                " LGPL and MPL-2.0 are allowed as unmodified dependencies only."
                if licence in DEPENDENCY_ONLY_LICENCES
                else ""
            )
            problems.append(
                f"{rel}: ported under {licence!r}, which may not be copied. "
                f"Allowed: {allowed}.{hint}"
            )
        if repo not in notices:
            problems.append(f"{rel}: ported from {repo}, which has no {NOTICES.name} entry.")
        elif sha not in notices:
            problems.append(
                f"{rel}: ported from {repo}@{sha}, but {NOTICES.name} names a different commit."
            )
    return problems


def _denied(licence: str) -> bool:
    text = licence.strip().lower()
    if not text:
        return True
    if any(allowed in text for allowed in DEPENDENCY_ALLOW_SUBSTRINGS):
        return False
    return any(denied in text for denied in DENIED_SUBSTRINGS)


def _run(tool: str, *args: str) -> str | None:
    """Run a scanner and return its stdout, or None if it could not run.

    ``shutil.which`` on Windows resolves these to a ``.CMD`` shim, which
    ``CreateProcess`` will not execute directly, so those go through ``cmd /c``.
    Every argument here is a literal from this file - nothing user-supplied
    reaches a shell.
    """
    resolved = shutil.which(tool)
    if resolved is None:
        return None

    cmd = [resolved, *args]
    if sys.platform == "win32" and resolved.lower().endswith((".cmd", ".bat")):
        cmd = ["cmd", "/c", resolved, *args]

    try:
        done = subprocess.run(  # noqa: S603
            cmd,
            capture_output=True,
            # These tools emit UTF-8. Decoding with the Windows default
            # codepage chokes on the first accented author name, which is a
            # silly reason for a licence check to fail.
            encoding="utf-8",
            errors="replace",
            timeout=300,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return done.stdout if done.returncode == 0 else None


def check_python_dependencies(*, strict: bool) -> list[str]:
    if shutil.which("pip-licenses") is None:
        message = "pip-licenses is not installed, so Python dependency licences were not checked."
        return [message] if strict else [f"skipped: {message}"]

    raw = _run("pip-licenses", "--format=json", "--with-urls")
    if raw is None:
        return ["pip-licenses failed to run."]

    problems: list[str] = []
    for package in json.loads(raw):
        name = str(package.get("Name", "?"))
        if name.lower().startswith(FIRST_PARTY_PREFIXES):
            continue
        licence = str(package.get("License", ""))
        if _denied(licence):
            problems.append(f"python dependency {name}: licence {licence!r} is not allowed.")
    return problems


def check_js_dependencies(*, strict: bool) -> list[str]:
    """`pnpm licenses list --json` keys packages by licence, which is all we need."""
    if shutil.which("pnpm") is None:
        message = "pnpm is not installed, so JS dependency licences were not checked."
        return [message] if strict else [f"skipped: {message}"]

    raw = _run("pnpm", "licenses", "list", "--json")
    if raw is None:
        return ["pnpm licenses list failed to run."]

    parsed: dict[str, list[dict[str, object]]] = json.loads(raw)
    problems: list[str] = []
    for licence, packages in parsed.items():
        if not _denied(licence):
            continue
        for package in packages:
            name = str(package.get("name", "?"))
            # Our own workspace packages carry the repo's proprietary licence
            # and are not third-party dependencies.
            if name.startswith("@fortitude/") or name.lower().startswith(FIRST_PARTY_PREFIXES):
                continue
            problems.append(f"js dependency {name}: licence {licence!r} is not allowed.")
    return problems


def report(problems: Iterable[str]) -> int:
    hard = [p for p in problems if not p.startswith("skipped: ")]
    soft = [p for p in problems if p.startswith("skipped: ")]

    for line in soft:
        print(f"check_licences: {line}")
    if hard:
        print("check_licences: licence rules broken (handover R17, docs/third-party.md):")
        print("")
        for line in hard:
            print(f"  - {line}")
        return 1
    print("check_licences: ok")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--strict",
        action="store_true",
        help="Treat a missing dependency scanner as a failure. CI passes this.",
    )
    parser.add_argument("--root", type=Path, default=REPO_ROOT)
    args = parser.parse_args(argv)

    problems = [
        *check_ported_files(args.root),
        *check_python_dependencies(strict=args.strict),
        *check_js_dependencies(strict=args.strict),
    ]
    return report(problems)


if __name__ == "__main__":
    sys.exit(main())
