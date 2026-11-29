#!/usr/bin/env bash
# Demo screenshots from the browser journey with the labelled MOCK model (no provider quota).
#
#   make demo-screenshots            run
#   make demo-screenshots-dry-run    print the plan; touches nothing (also: DRY_RUN=1)
#
# Safety (Phase 8.0):
# - Refuses to start if LLM_PROVIDER is exported in this shell (it would defeat the restore),
#   if the api container is not running, or if the running api says ENV=production.
# - Switches ONLY the api container to the mock, through this process's environment; .env is
#   never read or written by this script.
# - Restores the api from .env on success, failure and Ctrl-C/TERM (EXIT trap), then verifies
#   the provider the RUNNING api reports and fails loudly if it differs from the original.
# - Resets only the local SANDBOX demo orders, through this project's own compose `migrate`
#   service, and only when the api is not in production.
# - Writes screenshots to a temporary directory and replaces docs/screenshots/demo only when
#   every expected screenshot was produced.
set -euo pipefail

ROOT=$(cd "$(dirname "$0")/.." && pwd)
DEST="$ROOT/${DEMO_SHOTS:-docs/screenshots/demo}"
EXPECTED=(01-grounded-answer 02-awaiting-approval 03-approval-queue 04-verified-in-widget
  05-operator-inbox 06-human-reply 07-mobile 08-analytics)
cd "$ROOT"

say() { printf 'demo-screenshots: %s\n' "$*"; }
fail() { printf 'demo-screenshots: ERROR: %s\n' "$*" >&2; exit 1; }

plan() {
  say "plan:"
  say "  1. check: no exported LLM_PROVIDER; api running; api ENV is not production"
  say "  2. record the provider the running api reports"
  say "  3. restart only the api with LLM_PROVIDER=mock and verify it reports 'mock'"
  say "  4. reset the local SANDBOX demo orders (compose service 'migrate')"
  say "  5. run the E2E journey, screenshots to a temporary directory"
  say "  6. if all ${#EXPECTED[@]} screenshots exist, replace ${DEST#"$ROOT"/}"
  say "  7. always: restore the api from .env and verify the original provider"
}

if [ "${DRY_RUN:-0}" = "1" ]; then
  plan
  say "dry run: nothing was changed"
  exit 0
fi

[ -z "${LLM_PROVIDER+x}" ] || fail "LLM_PROVIDER is exported in this shell; run 'unset LLM_PROVIDER' first"
[ -n "$(docker compose ps --status running -q api)" ] || fail "the api container is not running (make up)"

read_api() {  # prints "<env> <provider>" as the running api sees them
  docker compose exec -T api python -c \
    "from app.config import get_settings as g; s = g(); print(s.env, s.llm_provider)"
}
read -r API_ENV ORIGINAL < <(read_api) || fail "could not read the api's configuration"
[ -n "${ORIGINAL:-}" ] || fail "could not read the api's provider"
[ "$API_ENV" != "production" ] || fail "refusing: the running api has ENV=production"
say "original provider: $ORIGINAL (env: $API_ENV)"

SWITCHED=0
TMP=$(mktemp -d)
restore() {
  local status=$?
  trap - EXIT INT TERM
  if [ "$SWITCHED" = "1" ]; then
    say "restoring the api from .env"
    if ! docker compose up -d --wait api >/dev/null; then
      printf 'demo-screenshots: ERROR: api restart failed; provider NOT restored\n' >&2
      status=1
    else
      local now
      now=$(read_api | awk '{print $2}') || now="unknown"
      if [ "$now" = "$ORIGINAL" ]; then
        say "verified: the running api reports provider '$now'"
      else
        printf "demo-screenshots: ERROR: provider NOT restored (expected '%s', got '%s')\n" \
          "$ORIGINAL" "$now" >&2
        status=1
      fi
    fi
  fi
  rm -rf "$TMP"
  exit "$status"
}
trap restore EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

say "switching only the api to the mock model"
SWITCHED=1
LLM_PROVIDER=mock docker compose up -d --wait api >/dev/null
[ "$(read_api | awk '{print $2}')" = "mock" ] || fail "the api did not switch to the mock"

say "resetting the SANDBOX demo orders"
docker compose run --rm migrate python -m sandbox.seed --reset

say "running the journey (screenshots to a temporary directory)"
(cd web && E2E_SCREENSHOTS="$TMP" pnpm exec playwright test journey.spec.ts \
  -g "customer and staff journey")

for name in "${EXPECTED[@]}"; do
  [ -s "$TMP/$name.png" ] || fail "missing screenshot $name.png; existing screenshots kept"
done

STAGE="$DEST.new.$$"
OLD="$DEST.old.$$"
rm -rf "$STAGE" && mkdir -p "$STAGE" && cp "$TMP"/*.png "$STAGE"/
mkdir -p "$(dirname "$DEST")"
[ -d "$DEST" ] && mv "$DEST" "$OLD"
mv "$STAGE" "$DEST"
rm -rf "$OLD"
say "screenshots written to ${DEST#"$ROOT"/}"
