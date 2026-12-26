"""``read_dotenv`` and ``dotenv_into_environ``.

Anything run straight from a shell — ``make migrate``, the database tests —
reads ``.env`` itself, because only the services started by
``scripts/dev.mjs`` get their environment from the supervisor.

The parser is deliberately small, and these tests are mostly about the two
things that bit the JavaScript one: a trailing comment on an empty value, and
quoted values that legitimately contain a ``#``.
"""

from __future__ import annotations

import os
from pathlib import Path

from fortitude_core.config import dotenv_into_environ, read_dotenv


def write(tmp_path: Path, body: str) -> Path:
    path = tmp_path / ".env"
    path.write_text(body, encoding="utf-8")
    return path


def test_a_missing_file_is_not_an_error(tmp_path: Path) -> None:
    """CI sets variables directly and ships no .env, so this has to be the
    quiet case rather than a crash."""
    assert read_dotenv(tmp_path / "nope") == {}


def test_plain_pairs(tmp_path: Path) -> None:
    path = write(tmp_path, "FORTITUDE_ENV=local\nLOG_LEVEL=info\n")
    assert read_dotenv(path) == {"FORTITUDE_ENV": "local", "LOG_LEVEL": "info"}


def test_comments_and_blank_lines(tmp_path: Path) -> None:
    path = write(tmp_path, "# a heading\n\nA=1\n   # indented\nB=2\n")
    assert read_dotenv(path) == {"A": "1", "B": "2"}


def test_an_export_prefix(tmp_path: Path) -> None:
    path = write(tmp_path, "export A=1\n")
    assert read_dotenv(path) == {"A": "1"}


def test_a_trailing_comment_is_stripped(tmp_path: Path) -> None:
    path = write(tmp_path, "METRICS_PORT_ENGINE=9101   # dev only\n")
    assert read_dotenv(path) == {"METRICS_PORT_ENGINE": "9101"}


def test_an_empty_value_with_a_comment_reads_as_empty(tmp_path: Path) -> None:
    """The bug this guards against: `.env.example` has `GIT_SHA=  # stamped at
    deploy`, and a parser that trims before stripping the comment returns the
    comment text as the git sha. It then ends up in every log line."""
    path = write(tmp_path, "GIT_SHA=    # stamped at deploy\n")
    assert read_dotenv(path) == {"GIT_SHA": ""}


def test_a_quoted_value_keeps_its_hash(tmp_path: Path) -> None:
    path = write(tmp_path, 'NOTE="a value # with a hash"\n')
    assert read_dotenv(path) == {"NOTE": "a value # with a hash"}


def test_quotes_are_removed(tmp_path: Path) -> None:
    path = write(tmp_path, "A=\"one\"\nB='two'\n")
    assert read_dotenv(path) == {"A": "one", "B": "two"}


def test_a_value_containing_an_equals_sign(tmp_path: Path) -> None:
    """A base64 value ends in padding, and a URL carries a query string."""
    path = write(tmp_path, "KEY=YWJjZA==\n")
    assert read_dotenv(path) == {"KEY": "YWJjZA=="}


def test_a_url_with_a_password_survives_intact(tmp_path: Path) -> None:
    path = write(tmp_path, "DATABASE_URL_APP=postgresql+psycopg://u:p@localhost:5432/d\n")
    assert read_dotenv(path) == {"DATABASE_URL_APP": "postgresql+psycopg://u:p@localhost:5432/d"}


def test_lines_without_an_equals_sign_are_skipped(tmp_path: Path) -> None:
    path = write(tmp_path, "this is not a pair\nA=1\n")
    assert read_dotenv(path) == {"A": "1"}


def test_the_real_environment_wins(tmp_path: Path, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """CI sets variables directly, and a stray .env on a build machine must
    not override them."""
    monkeypatch.setenv("FORTITUDE_TEST_KEY", "from-the-environment")
    path = write(tmp_path, "FORTITUDE_TEST_KEY=from-the-file\nFORTITUDE_TEST_OTHER=from-the-file\n")

    dotenv_into_environ(path)

    assert os.environ["FORTITUDE_TEST_KEY"] == "from-the-environment"
    assert os.environ["FORTITUDE_TEST_OTHER"] == "from-the-file"
    monkeypatch.delenv("FORTITUDE_TEST_OTHER", raising=False)
