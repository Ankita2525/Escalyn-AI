#!/bin/sh
# Create .env with random local secrets, or add keys that a newer version needs.
# Existing values are NEVER changed (the database volume depends on them).
set -eu
umask 077
VOLUME=escalyn_pgdata

# Postgres reads POSTGRES_PASSWORD only when it first creates the volume. Every copy of this
# project shares that volume (compose project name "escalyn"). So generating a new password
# in a fresh folder would lock you out of your existing data. Refuse instead.
if ! grep -q '^POSTGRES_PASSWORD=.' .env 2>/dev/null \
  && command -v docker >/dev/null 2>&1 \
  && docker volume inspect "$VOLUME" >/dev/null 2>&1; then
  cat >&2 <<MSG
Stopped: the database volume "$VOLUME" already exists, but this folder's .env has no
POSTGRES_PASSWORD. A new random password would NOT match the existing database.

  Keep your data:   copy the .env from the folder you used before, then run this again:
                    cp -p /path/to/previous/escalyn-ai/.env .env
  Do not delete the volume to get past this message: it holds your database.

Nothing was changed.
MSG
  exit 1
fi

touch .env
chmod 600 .env
for key in POSTGRES_PASSWORD APP_DB_PASSWORD WORKER_DB_PASSWORD DEV_AUTH_SECRET \
  CUSTOMER_TOKEN_SECRET SANDBOX_SERVICE_SECRET SANDBOX_DB_PASSWORD; do
  if ! grep -q "^$key=." .env; then
    [ -z "$(tail -c1 .env)" ] || echo >> .env
    printf '%s=%s\n' "$key" "$(openssl rand -hex 32)" >> .env
    echo "Added $key to .env"
  fi
done

# Phase 8B closeout: the crawl runner's database password, as a Docker secret file (not in
# .env, which is never rewritten). Owner-only; never packaged; generated once, never changed.
mkdir -p .secrets
chmod 700 .secrets
if [ ! -s .secrets/crawl_db_password ]; then
  openssl rand -hex 32 > .secrets/crawl_db_password
  echo "Created .secrets/crawl_db_password"
fi
chmod 600 .secrets/crawl_db_password
