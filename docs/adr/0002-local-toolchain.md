# ADR 0002 — Local development runs natively, not in Docker

- **Status:** accepted
- **Date:** 2026-10-31
- **Milestone:** F1
- **Decides:** how a developer runs Fortitude locally, given the machine this is
  being built on.

## Context

Handover 3.5 describes local development as `docker compose up`: Postgres,
mailpit and the five Python services in containers. That is the right shape, and
it is what CI's e2e job will use.

The machine this build runs on cannot do it well:

| | Found |
| --- | --- |
| RAM | 7.8 GB |
| Docker | not installed |
| WSL2 | not installed (Docker Desktop on Windows needs it) |
| Python | 3.14.5 only; the handover specifies 3.12 |
| uv, pnpm, GNU make, PostgreSQL, psql | none installed |

Docker Desktop would mean a WSL2 install, a reboot, roughly 2 GB of download,
and 2–4 GB of RAM held while running — on 7.8 GB, next to a Next.js dev server
and five Python processes. The repo already knew this: the Kisa-era
`infra/docker-compose.yml` carried the comment *"Docker is not installed on the
development laptop and running five processes on 7.8 GB of RAM is miserable."*

The founder was asked and chose the native path.

## Decision

**Local development is native. `docker-compose.yml` stays, and stays working.**

Installed, all without admin except PostgreSQL:

| Tool | Version | How |
| --- | --- | --- |
| uv | 0.13.6 | `pip install uv`, binary copied to `~/.local/bin` |
| Python | 3.12.16 | `uv python install 3.12`; pinned by `.python-version` |
| pnpm | 12.16.1 | `npm install -g pnpm` |
| GNU make | 4.4.1 | `winget install ezwinports.make` |
| PostgreSQL | 17.11 | `winget install PostgreSQL.PostgreSQL.17`, Windows service on 5432 |

Three consequences, each with a guard so it cannot leak into production:

### 1. `make dev` is native; `make dev-docker` is the container path

`make dev` starts the local PostgreSQL service and the Python services directly.
`make dev-docker` runs `docker compose up` for anyone who has Docker, and CI's
e2e job uses the compose file, so it does not rot.

### 2. The signer listens on loopback TCP when it cannot use a Unix socket

Production gives the signer two Unix sockets whose **group ownership is the
trust boundary** (handover TB3): `signer.sock` is group `fortitude-engine`,
`signer-keys.sock` is group `fortitude-api`, both 0660. That is how the api is
prevented from reaching the order methods.

asyncio cannot serve a Unix socket on Windows, so on Windows the signer binds
two loopback TCP ports instead (`SIGNER_TRANSPORT=tcp`, the default from
`default_transport()`).

**This is weaker, and it is only ever allowed locally.** The config validator
(F2) refuses `SIGNER_TRANSPORT=tcp` when `FORTITUDE_ENV=prod`, the same way it
refuses `KMS_MODE=local` in prod. Locally there is no KMS and no real Delta key:
the dev signer encrypts with a dev master key and talks to testnet. The
socket-permission control is tested on Linux, in CI and on the box, by
`test_only_signer_decrypts.py` and the `iptables.rules` assertion (F7).

### 3. The local Postgres superuser password is `dev_postgres_pw`

It is in `docker-compose.yml` and in this ADR on purpose, in the same class as
the `dev_app_pw` role passwords the handover itself commits to `.env.example`.
It reaches nothing but a localhost instance holding test data. `.gitleaks.toml`
allow-lists that exact string and nothing that looks like a real one.

### 4. On Windows the services install the selector event loop

*Added in F3, when the first async database connection was opened.*

Python 3.12 on Windows defaults to `ProactorEventLoop`, and psycopg's async
connection refuses to run on it — *"Psycopg cannot use the 'ProactorEventLoop'
to run in async mode"*. Without it a service starts, answers its health check,
and fails on its first query, which is the worst shape a start-up failure can
have.

So `fortitude_core.db.use_selector_event_loop()` is the first line of every
service's `main`, and `db/tests/conftest.py` calls the same function at import
time. It is a no-op on Linux, which is what CI and the box run.

Unlike consequence 2, this one is **not** refused in prod. There is nothing to
refuse: on Linux the function does nothing, so a production service cannot end
up in the dev configuration by accident.

## Alternatives considered

**Docker Desktop, as the handover describes.** Rejected on this machine for the
RAM and the WSL2 install. It remains the supported path for any machine that has
it, which is why the compose file is maintained rather than deleted.

**Write the code and run nothing.** Rejected. Everything from F3 onward — RLS,
append-only audit, the job queue's `SKIP LOCKED` behaviour, the risk engine's
limits, the order state machine — is only meaningfully tested against a real
PostgreSQL. Unverified code in the money path is exactly what the handover's
must-pass list exists to prevent.

**Portable PostgreSQL binaries instead of the service installer.** Would have
avoided the one admin prompt, but a service that starts with the machine is less
to remember, and `pg_ctl` babysitting is its own tax.

## Consequences

- A second developer on macOS or Linux gets Unix sockets and can use either
  path. Nothing about the production topology changes.
- `make check` runs fully on this machine: ruff, mypy `--strict`, the import
  contracts, the grep and licence guards, 148 Python tests and 105 TypeScript
  tests.
- `make dev-docker` is **not** exercised on this machine. CI's e2e job is what
  proves the compose file still works, so a change to it must not be merged on
  a green local `make check` alone.
- The Windows TCP fallback is a real difference between local and production.
  F7's signer tests that depend on socket groups are Linux-only and will skip
  locally with a clear reason rather than passing vacuously.
