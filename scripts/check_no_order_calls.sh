#!/bin/sh
# R3 and the venue seam, the grep half: NOTHING may name a venue private
# endpoint, a signing header, or a KMS decrypt call.
#
# Before the paper-trading pivot this rule had one exemption, services/signer/,
# because exactly one process was allowed to hold a key and sign a request.
# That process is gone: Fortitude is paper-only, there is no key to decrypt and
# no request to sign, so the exemption is gone with it and the rule is now
# absolute. Market data comes from the venue's *public* endpoints through
# fortitude_core.venues, and fills come from the paper venue.
#
# The import-linter contracts in .importlinter catch a forbidden *import*. This
# catches a forbidden *string* - someone calling the venue over raw httpx, or
# reaching for boto3's KMS client, without importing anything the linter knows
# about. Both halves are needed; neither subsumes the other.
#
#   sh scripts/check_no_order_calls.sh [root]
#
# Exits 1 and prints every offending line when it finds one. tests/guards/
# test_guards_catch_violation.py plants a violation in a temporary tree and
# asserts this script fails on it, so the guard is tested rather than trusted.

set -eu

ROOT="${1:-.}"

# Kept in one place so the guard test and the error message agree.
PATTERNS='/v2/orders|orders/leverage|/v2/positions|/v2/wallet|/v2/fills|"api-key"|delta_private|kms\.decrypt|GenerateDataKey|boto3\.client\(.kms'

# Why each exemption exists:
#   docs, infra       prose and IAM policy JSON, which name KMS actions legitimately
#   archive           the retired Kisa code, kept read-only
#   fake_venue.py     the offline venue double; it must answer the same paths
#   *guard*.py        the tests that assert this rule, which quote the patterns
#   this script       it holds the patterns, so it matches itself
#   lock files        a package named "kms-something" is not a KMS call
#   .claude           agent worktrees: a full checkout each, scanned on their own
#   node_modules, .git, .venv, build output
# Every glob is anchored with **/ so the exemptions hold whether ROOT is "." or
# an absolute path: ripgrep matches globs against the path it prints, not against
# the directory it was told to search.
if command -v rg >/dev/null 2>&1; then
  MATCHES=$(rg -n --no-heading -e "$PATTERNS" \
    --glob '!**/docs/**' \
    --glob '!**/infra/**' \
    --glob '!**/archive/**' \
    --glob '!**/fake_venue.py' \
    --glob '!**/*guard*.py' \
    --glob '!**/check_no_order_calls.sh' \
    --glob '!**/.claude/**' \
    --glob '!**/node_modules/**' \
    --glob '!**/.venv/**' \
    --glob '!**/.next/**' \
    --glob '!**/package-lock.json' \
    --glob '!**/pnpm-lock.yaml' \
    "$ROOT" || true)
else
  # Portable fallback, so the guard still runs where ripgrep is not installed.
  MATCHES=$(grep -rnE "$PATTERNS" "$ROOT" \
    --exclude-dir=.git --exclude-dir=.claude --exclude-dir=node_modules --exclude-dir=.venv \
    --exclude-dir=.next --exclude-dir=docs --exclude-dir=infra --exclude-dir=archive \
    --exclude-dir=__pycache__ --exclude='fake_venue.py' --exclude='*guard*.py' \
    --exclude='check_no_order_calls.sh' --exclude='package-lock.json' --exclude='pnpm-lock.yaml' \
    2>/dev/null || true)
fi

if [ -n "$MATCHES" ]; then
  echo "check_no_order_calls: venue private endpoints, signing headers and KMS decrypt"
  echo "have no place in a paper-only product. Found:"
  echo ""
  echo "$MATCHES"
  echo ""
  echo "Market data goes through fortitude_core.venues and the venue's public"
  echo "endpoints; fills come from the paper venue. If it is a test asserting the"
  echo "rule, name the file so it matches *guard*.py. Nothing else is exempt."
  exit 1
fi

exit 0
