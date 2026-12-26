# ADR 0003 — pglast is dropped: GPL-3.0 fails R17

- **Status:** accepted
- **Date:** 2026-10-31
- **Milestone:** F1
- **Decides:** what replaces pglast in `test_migrations.py`.

## Context

The Kisa repo used [pglast](https://github.com/lelit/pglast) as a dev dependency
so `services/engine/tests/test_migrations.py` could parse each migration with
libpg_query — PostgreSQL's own parser — and catch a syntax error before it was
applied. A good test, and the only thing in the repo that used pglast.

**pglast is GPL-3.0-or-later.** Handover R17 and `docs/third-party.md` are
explicit:

- copy or port only MIT, Apache-2.0, BSD-2/3, 0BSD, ISC, NCSA;
- MPL-2.0 and LGPL as **unmodified dependencies only**;
- GPL and AGPL are **ideas only** — not copied, and not depended on.

GPL is not on the dependency-allowed list. `scripts/check_licences.py` caught it
on its first run, which is the guard doing its job on inherited code rather than
on something new.

(libpg_query itself, the C library underneath, is BSD-licensed. The GPL is
pglast's own Python binding.)

## Decision

**Drop pglast. Ask a real PostgreSQL server to parse the migration instead.**

`TestTheyParse::test_postgres_applies_them_in_order` now opens a connection,
sends **all** the migrations in filename order inside one transaction, and always
rolls back. PostgreSQL has transactional DDL, so nothing is left behind.

One transaction, not one per file, because the migrations are cumulative: 0002
adds foreign keys to tables 0001 creates. The first attempt parametrised over
the files and rolled back after each — it failed with
`relation "users" does not exist`, which said nothing about whether the
migrations are valid. Running the sequence is both more faithful and a stronger
test than parsing the files apart.

It is marked `db` and skips with a reason when no server is reachable, so
`make test` stays network-free and `make test-db` runs it. Verified against
PostgreSQL 17.11: all three migrations apply.

Two options were considered first:

**sqlglot (MIT).** Tried and rejected on evidence: it fails on
`COMMENT ON ... IS` with a concatenated multi-line string, which two of the
three migrations use. Rewriting the migrations to suit the parser would be the
tail wagging the dog.

**Keep pglast as "only a dev dependency, never distributed".** Rejected. It is
a defensible legal reading, but R17 is written as an absolute and section 2 says
section 2 always wins. A rule with a quiet exception is not a rule, and the next
exception would be argued the same way.

## Consequences

- **The replacement is a stronger test, not a weaker one.** It is answered by
  the same server version that will run the migration, not by a binding to a
  vendored copy of its parser.
- It no longer runs in `make test`. Three test cases moved from the no-network
  suite to the `db` suite. Handover 8.1 already gives CI a **db** job with a
  Postgres 17 service container, which is where they belong.
- Three pglast-parametrised cases become one `db`-marked test, which
  `make test` deselects and `make test-db` runs. It is not lost; it needs a
  database.
- F3 replaces these migrations with Alembic revisions and
  `db/tests/test_migrations.py` (up → down → up), at which point this test's job
  is done by the real thing.
- `pip-licenses` runs in CI through `scripts/check_licences.py --strict`, so the
  next GPL dependency fails the build rather than being noticed later.
