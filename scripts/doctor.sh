#!/bin/sh
# Safe diagnostics for .env and database password problems.
# Prints key NAMES and pass/fail only. It never prints, logs or passes a secret as a
# command-line argument, and it changes nothing.
set -u
KEYS="POSTGRES_PASSWORD APP_DB_PASSWORD WORKER_DB_PASSWORD SANDBOX_DB_PASSWORD \
DEV_AUTH_SECRET CUSTOMER_TOKEN_SECRET SANDBOX_SERVICE_SECRET"
problems=0
bad() { echo "  PROBLEM  $*"; problems=$((problems + 1)); }
ok() { echo "  ok       $*"; }

# The value docker compose would read from .env (the last assignment wins).
env_value() {
  sed -n "s/^$1=//p" .env | tail -n 1 | tr -d '\r' | sed -e 's/^"\(.*\)"$/\1/' -e "s/^'\(.*\)'\$/\1/"
}

echo "1. .env file ($(pwd)/.env)"
if [ ! -f .env ]; then
  bad ".env is missing in this folder. Copy your previous one, or run 'make env'."
  exit 1
fi
for key in $KEYS; do
  count=$(grep -c "^$key=" .env)
  if [ -z "$(env_value "$key")" ]; then bad "$key is missing or empty"
  elif [ "$count" -gt 1 ]; then bad "$key appears $count times; only the last one is used"
  else ok "$key is set"
  fi
done

echo "2. Shell variables (they silently override .env in docker compose)"
shadowed=0
for key in $KEYS GROQ_API_KEY LLM_PROVIDER LLM_MODEL; do
  if printenv "$key" >/dev/null 2>&1; then
    shadowed=1
    if [ "$(printenv "$key")" = "$(env_value "$key")" ]; then
      echo "  note     $key is also exported in your shell (same value)"
    else
      bad "$key is exported in your shell with a DIFFERENT value. Run: unset $key"
    fi
  fi
done
[ "$shadowed" = 1 ] || ok "none exported"

echo "3. Docker"
if ! command -v docker >/dev/null 2>&1 || ! docker info >/dev/null 2>&1; then
  bad "Docker is not running"
  exit 1
fi
if docker volume inspect escalyn_pgdata >/dev/null 2>&1; then
  ok "volume escalyn_pgdata exists (created $(docker volume inspect -f '{{.CreatedAt}}' escalyn_pgdata))"
  echo "           Its owner password is the one in the .env used when it was FIRST created."
else
  echo "  note     no database volume yet; the first 'make up' will create it"
fi

echo "4. Password check against the running database"
if [ -z "$(docker compose ps -q --status running db 2>/dev/null)" ]; then
  echo "  skipped  database not running. Start only it with: docker compose up -d --wait db"
else
  for pair in escalyn:POSTGRES_PASSWORD escalyn_app:APP_DB_PASSWORD \
    escalyn_worker:WORKER_DB_PASSWORD escalyn_sandbox:SANDBOX_DB_PASSWORD; do
    role=${pair%%:*}
    key=${pair#*:}
    # -h db (not 127.0.0.1, which the image trusts without a password). The value travels
    # through the environment, never through the argument list.
    if PGPASSWORD="$(env_value "$key")" docker compose exec -T -e PGPASSWORD db \
      psql -h db -U "$role" -d escalyn -tAc 'select 1' >/dev/null 2>&1; then
      ok "$role accepts $key"
    elif [ "$role" = escalyn ]; then
      bad "$role rejects $key. This .env is not the one that created the volume."
      echo "           Fix: copy that original .env here. Do not edit or delete the volume."
    else
      bad "$role rejects $key (or does not exist yet). 'make up' re-applies it from .env."
    fi
  done
  # Crawl runner (Phase 8B closeout): password in a Docker secret file, not in .env.
  if [ -s .secrets/crawl_db_password ]; then
    if PGPASSWORD="$(cat .secrets/crawl_db_password)" docker compose exec -T -e PGPASSWORD db \
      psql -h db -U escalyn_crawl -d escalyn -tAc 'select 1' >/dev/null 2>&1; then
      ok "escalyn_crawl accepts .secrets/crawl_db_password"
    else
      bad "escalyn_crawl rejects .secrets/crawl_db_password (or does not exist yet). Run 'make up'."
    fi
  else
    bad ".secrets/crawl_db_password is missing. Run 'make env' (it never changes .env)."
  fi
fi

echo
if [ "$problems" = 0 ]; then echo "No problems found."; else echo "$problems problem(s) found."; fi
[ "$problems" = 0 ]
