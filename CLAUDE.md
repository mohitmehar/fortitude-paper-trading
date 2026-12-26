# CLAUDE.md

Instructions for AI coding sessions in this repo, and a short guide for people.
`docs/architecture.md` explains how the parts work.

## Rules

Each is enforced by a test, a lint or a CI gate.

1. **Rupees first.** Every figure a trader acts on is in rupees. Dollars, contracts and leverage sit one tap behind.
2. **No position without a stop.** The stop triggers on mark price. If it cannot be placed, the entry is cancelled. Leverage is explicit on every order and never above 5x.
3. **The model never places an order.** It has no order tool, shell, code execution or SQL. Every number comes from code. Nothing the model wrote is fed back into a prompt.
4. **Cards are the contract.** Every trade, rule, strategy and mandate is validated against a JSON schema in `packages/schemas`. Values the AI filled in show amber until the trader confirms them.
5. **The risk engine runs on every order,** at card build and again just before the paper venue.
6. **Audit is append-only.** Each audit row is written in the same transaction as the change it describes.
7. **Row-level security on every user table,** enabled and forced. No runtime role can bypass it.
8. **No trading data goes to third parties.** Model calls carry only what the task needs.
9. **Screens say "live prices".** The price source is an internal detail of the venue adapter.
10. **Licences.** Copy or port only MIT, Apache-2.0, BSD, ISC or 0BSD code, with a header and a notice.
11. **Fail closed for entries, never for exits.** A price over 30 seconds old blocks a new entry. Nothing blocks a cancel, a stop or a close.
12. **No secrets in logs, code, fixtures or the front-end bundle.**

## Conventions

- **Money:** rupees are integer paise. Dollar prices, rates and fees are `Decimal`. No `float` in money code. Sizes round down; "most you can lose" rounds up.
- **Time:** store UTC, show Asia/Kolkata. The trading day starts at 00:00 UTC.
- **Python:** `ruff`, `mypy --strict`, `pytest`. **TypeScript:** strict.
- **Migrations:** Alembic running hand-written SQL. Every new table gets forced row-level security in the same change.
- **Tests first** for anything in the money path. CI never calls the network.
- **Venue access** goes through `fortitude_core/venues` only, and that interface has no method that can place an order.

## Commands

```
make install   # uv sync + pnpm install
make dev       # local postgres, the services and the web app on :3000
make check     # lint, types, guards, schema diff, unit tests
make test-db   # suites that need a real Postgres 17
make e2e       # Playwright against the real api and a generated venue pack
make evals     # AI eval suites
```
