#!/usr/bin/env bash
# `make crawler-isolation`: proves the crawler's network boundary on the running stack.
# Starts the LOCAL fixture overlay (docker-compose.crawl-fixture.yml), runs
# scripts/crawler_isolation.py inside the crawler, egress-proxy and crawl-runner containers,
# then ALWAYS restores the normal configuration (no fixture, no test host names).
# Never touches the database volume; prints no secret.
set -uo pipefail
cd "$(dirname "$0")/.."
FIXTURE=(-f docker-compose.yml -f docker-compose.crawl-fixture.yml)
SERVICES=(egress-proxy crawler crawl-runner api)

restore() {
  echo "== restoring the normal configuration (fixture removed)"
  docker compose "${FIXTURE[@]}" rm -sf crawl-fixture >/dev/null 2>&1
  docker compose up -d --wait "${SERVICES[@]}" >/dev/null 2>&1 || echo "WARNING: restore failed: run make up"
  for svc in api crawler crawl-runner egress-proxy; do
    # Read the environment first: a failed `exec` must not look like "no test setting".
    if ! env_out=$(docker compose exec -T "$svc" env 2>/dev/null) || ! grep -q '^PATH=' <<<"$env_out"; then
      echo "WARNING: could not read $svc's environment: restore not verified, run make up"; exit 1
    fi
    if grep -qE '^(CRAWL_TEST_HOSTS|CRAWLER_TEST_HOSTS|EGRESS_TEST_FIXTURE)=' <<<"$env_out"; then
      echo "WARNING: $svc still has a test-only setting: run make up"; exit 1
    fi
  done
  echo "   restored: no service has a test-only crawl setting"
}

if [ "${KEEP_FIXTURE:-}" != "1" ]; then trap restore EXIT; fi
echo "== starting the fixture overlay (local only)"
docker compose "${FIXTURE[@]}" up -d --build --wait crawl-fixture "${SERVICES[@]}" >/dev/null || exit 1
status=0
for role in crawler egress-proxy crawl-runner api worker; do
  docker compose exec -T "$role" python - "$role" < scripts/crawler_isolation.py || status=1
done
echo "crawler isolation check: host"
for svc in egress-proxy crawler crawl-runner; do
  # A published port shows up as a HostPort binding; EXPOSE alone (null) is not reachable.
  # The container must be running and inspectable: otherwise this is a FAILURE, not a pass.
  cid=$(docker compose ps -q --status running "$svc")
  if [ -z "$cid" ] || ! ports=$(docker inspect -f '{{json .NetworkSettings.Ports}}' "$cid") || [ -z "$ports" ]; then
    echo "  FAIL  [host] $svc is not running or cannot be inspected"; status=1
  elif grep -q HostPort <<<"$ports"; then
    echo "  FAIL  [host] $svc publishes a port on the host"; status=1
  else
    echo "  PASS  [host] $svc publishes no port on the host"
  fi
done
if [ $status -eq 0 ]; then echo "crawler-isolation: ALL CHECKS PASSED"; else echo "crawler-isolation: FAILED"; fi
exit $status
