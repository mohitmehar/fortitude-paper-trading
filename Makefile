# Fortitude. Targets are the ones CLAUDE.md promises; `make check` is the gate
# that must be green before a milestone is done.
#
# Recipes are POSIX sh. On Windows, run them from Git Bash (GNU make picks up
# sh.exe from PATH there); see docs/adr/0002-local-toolchain.md.

.DEFAULT_GOAL := help
.PHONY: help gate-local dev dev-docker down migrate migrate-down db-reset test test-db test-testnet mail \
        check lint types guards schemas-diff gen-schemas gen-api evals e2e \
        gen-vapid gen-local-kms fmt

UV ?= uv
PNPM ?= pnpm

help: ## Show this help
	@grep -hE '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) \
	  | awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-16s\033[0m %s\n", $$1, $$2}'

install: ## Install both workspaces from the lockfiles
	$(UV) sync --all-packages
	$(PNPM) install

# ---------------------------------------------------------------------------
# Running it
# ---------------------------------------------------------------------------
dev: ## Start postgres, the Python services and the web app
	node scripts/dev.mjs

dev-docker: ## Same, but every service in a container (needs Docker)
	docker compose up --build

down: ## Stop whatever `make dev` or `make dev-docker` started
	node scripts/dev.mjs --down

# ---------------------------------------------------------------------------
# Database
# ---------------------------------------------------------------------------
migrate: ## alembic upgrade head, as fortitude_migrator
	$(UV) run alembic -c db/alembic.ini upgrade head

migrate-down: ## Roll back one revision
	$(UV) run alembic -c db/alembic.ini downgrade -1

db-reset: ## Drop, recreate and migrate the local database
	node scripts/dev.mjs --db-reset
	$(MAKE) migrate

# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------
test: ## Unit tests, no network and no database
	@# `not network` as well as `not testnet`: the market-data adapter has one
	@# test that would hit the venue's live public feed (spec 01's gate). It is
	@# marked and skipped rather than deleted, so the outstanding gate is
	@# visible - but it must never be part of `make test`.
	$(UV) run pytest -m "not testnet and not db and not network"
	$(PNPM) test

test-db: ## Tests that need a migrated Postgres (RLS, append-only, migrations)
	$(UV) run pytest -m db

test-testnet: ## Delta testnet suite. Needs DELTA_TESTNET_* and a whitelisted IP
	$(UV) run pytest -m testnet

e2e: ## Playwright against the running stack
	$(PNPM) e2e

evals: ## AI eval suites; exits 1 below bar
	$(UV) run python evals/run.py $(if $(SUITE),--suite $(SUITE),)

# ---------------------------------------------------------------------------
# Gates. `make check` is what every milestone has to pass.
# ---------------------------------------------------------------------------
check: lint types guards schemas-diff test ## Everything CI runs bar e2e and the security scans

gate-local: ## All four CI gates + the web build on this computer, one report (.gate-local/REPORT.md)
	sh scripts/gate_local.sh

audit: ## Known vulnerabilities in both dependency trees
	@# pip-audit against the *exported* lockfile, not the environment: our own
	@# workspace packages are not on PyPI, so auditing the environment makes
	@# --strict fail on every one of them. --no-emit-workspace leaves them out
	@# and keeps all 337 third-party pins.
	$(UV) export --format requirements-txt --no-emit-workspace --no-hashes --all-packages \
	  > .audit-requirements.txt
	$(UV) run pip-audit --strict -r .audit-requirements.txt
	rm -f .audit-requirements.txt
	$(PNPM) audit --audit-level=high

lint: ## ruff + eslint + prettier
	$(UV) run ruff check .
	$(UV) run ruff format --check .
	$(PNPM) lint
	$(PNPM) format:check

fmt: ## Fix what lint can fix
	$(UV) run ruff check --fix .
	$(UV) run ruff format .
	$(PNPM) format

types: ## mypy --strict + tsc --noEmit
	$(UV) run mypy
	$(PNPM) typecheck

guards: ## The static halves of R1, R4, R7 and R10
	$(UV) run lint-imports
	sh scripts/check_no_order_calls.sh
	$(UV) run python scripts/check_no_float_money.py
	@# --strict: a licence scanner that is not installed is a failure, not a
	@# shrug. Both scanners are in the lockfiles, so there is no excuse for one
	@# to be missing.
	$(UV) run python scripts/check_licences.py --strict

schemas-diff: gen-schemas ## Fail if generated types are not committed
	@# Only the generated trees. Diffing all of packages/schemas would fail on
	@# any work in progress on a hand-written schema, which is not what this
	@# gate is about: it asks whether regenerating changes the committed output.
	@# Refresh the stat cache first. Both generators rewrite every file whether
	@# or not its bytes change, so git sees a new mtime and calls it dirty until
	@# something reads it properly. `git diff` then reports a change and prints
	@# nothing, which has now cost two people an investigation. This asks the
	@# question the gate means: have the CONTENTS changed?
	@git update-index --refresh -- packages/schemas/ts/src/generated packages/schemas/py/fortitude_schemas/generated >/dev/null || true
	git diff --exit-code -- \
	  packages/schemas/ts/src/generated \
	  packages/schemas/py/fortitude_schemas/generated

gen-schemas: ## JSON Schema -> TypeScript + Pydantic
	sh packages/schemas/scripts/gen.sh

gen-api: ## FastAPI OpenAPI -> apps/web/lib/api
	$(UV) run python scripts/gen_openapi.py
	$(PNPM) --filter @fortitude/web exec openapi-typescript ../../packages/schemas/openapi.json -o lib/api/schema.d.ts

# ---------------------------------------------------------------------------
# Local helpers
# ---------------------------------------------------------------------------
mail: ## A local mail sink on :1025, so sign-in works without Docker
	$(UV) run python scripts/dev_mail.py

gen-vapid: ## Print a VAPID keypair for .env
	$(UV) run python scripts/gen_vapid.py

gen-local-kms: ## Print 32 random bytes, base64, for LOCAL_KMS_MASTER_KEY_B64
	$(UV) run python -c "import base64,os;print(base64.b64encode(os.urandom(32)).decode())"

