#!/usr/bin/env bash
# `make voice-isolation`: the speech service's network boundary, probed with real sockets from
# inside the running containers (Phase 8C). Prints names and outcomes only, never values.
#
# A check passes only on POSITIVE evidence: the probe must run and print its own marker. A
# stopped container, a missing interpreter or a failed `docker exec` is a FAILURE, never a pass.
set -uo pipefail
cd "$(dirname "$0")/.."
docker compose up -d --wait speech api >/dev/null || exit 1
status=0

docker compose exec -T speech python - speech < scripts/crawler_isolation.py || status=1
docker compose exec -T api python - api-voice < scripts/crawler_isolation.py || status=1

echo "voice isolation check: host and other services"

# The container must exist and be running before its port bindings mean anything.
cid=$(docker compose ps -q --status running speech)
if [ -z "$cid" ]; then
  echo "  FAIL  [host] the speech container is not running (cannot inspect its ports)"; status=1
elif ports=$(docker inspect -f '{{json .NetworkSettings.Ports}}' "$cid") && [ -n "$ports" ]; then
  if grep -q HostPort <<<"$ports"; then
    echo "  FAIL  [host] speech publishes a port on the host"; status=1
  else
    echo "  PASS  [host] speech publishes no port on the host"
  fi
else
  echo "  FAIL  [host] could not inspect the speech container"; status=1
fi

# The probe prints BLOCKED only when it ran inside the container AND the connection failed.
probe="import socket
try:
    socket.create_connection(('speech', 8300), timeout=3)
    print('REACHED')
except OSError:
    print('BLOCKED')"
for svc in worker crawler crawl-runner egress-proxy sandbox; do
  if [ -z "$(docker compose ps -q --status running "$svc")" ]; then
    echo "  FAIL  [$svc] is not running: the probe could not be executed"; status=1
    continue
  fi
  out=$(docker compose exec -T "$svc" python -c "$probe" 2>/dev/null) || out="PROBE-FAILED"
  case "$out" in
    BLOCKED) echo "  PASS  [$svc] cannot reach the speech service" ;;
    REACHED) echo "  FAIL  [$svc] can reach the speech service"; status=1 ;;
    *) echo "  FAIL  [$svc] the probe did not run ($out): not counted as a pass"; status=1 ;;
  esac
done

if [ $status -eq 0 ]; then echo "voice-isolation: ALL CHECKS PASSED"; else echo "voice-isolation: FAILED"; fi
exit $status
