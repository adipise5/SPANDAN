#!/usr/bin/env bash
# Runtime network isolation check for the Docker deployment (Phase 1, O5).
#
#   bash tests/docker/isolation_check.sh            # needs Docker, the spandan:v6 image and ollama/ollama
#
# Starts the runtime stack (`docker compose up`, never the setup profile) under its own project name, plus a canary
# HTTP server that stands in for "the internet": one copy on a separate ordinary bridge network and one published
# on the host. Then it checks:
#   1. a throwaway container on the default bridge CAN reach both canaries (so the probe itself works);
#   2. the app reaches Ollama by name, and the host reaches the app on 127.0.0.1 through the gateway;
#   3. the app container (a fresh Python process: the app's own egress guard is not loaded, i.e. bypassed) and the
#      Ollama container reach neither canary, nor a public address, nor resolve a public name, and have no default
#      route; the gateway cannot reach Ollama.
# Exit status 0 only if every check passes. Prints one line per check. Cleans up after itself.
set -u
cd "$(dirname "$0")/../.."

PROJECT=spandan_isolation_check
PORT=${SPANDAN_ISO_PORT:-18765}
CANARY_PORT=${SPANDAN_ISO_CANARY_PORT:-18999}
COMPOSE=(docker compose -p "$PROJECT" -f docker-compose.yml)
FAIL=0

pass() { echo "PASS  $*"; }
fail() { echo "FAIL  $*"; FAIL=1; }

cleanup() {
  docker rm -f "${PROJECT}_canary" "${PROJECT}_canary_host" >/dev/null 2>&1
  "${COMPOSE[@]}" down -v --remove-orphans >/dev/null 2>&1
  docker network rm "${PROJECT}_outside" >/dev/null 2>&1
}
trap cleanup EXIT
cleanup

# TCP probe usable in both images: python in the app image, bash /dev/tcp in the Ollama image.
py_probe() {  # container-service host port -> prints OPEN or CLOSED
  "${COMPOSE[@]}" exec -T -e SPANDAN_EGRESS_GUARD=0 "$1" python -c "
import socket, sys
try:
    socket.create_connection(('$2', $3), timeout=4).close(); print('OPEN')
except OSError:
    print('CLOSED')"
}
sh_probe() {
  "${COMPOSE[@]}" exec -T "$1" bash -c "timeout 5 bash -c 'exec 3<>/dev/tcp/$2/$3' 2>/dev/null && echo OPEN || echo CLOSED"
}

echo "Starting the runtime stack (no setup profile)..."
SPANDAN_PORT=$PORT "${COMPOSE[@]}" up -d --no-build ollama spandan gateway >/dev/null 2>&1 || { echo "compose up failed"; exit 2; }

docker network create "${PROJECT}_outside" >/dev/null
docker run -d --name "${PROJECT}_canary" --network "${PROJECT}_outside" spandan:v6 \
  python -m http.server 8000 >/dev/null
docker run -d --name "${PROJECT}_canary_host" -p "0.0.0.0:${CANARY_PORT}:8000" spandan:v6 \
  python -m http.server 8000 >/dev/null
CANARY_IP=$(docker inspect -f '{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}' "${PROJECT}_canary")
HOST_IP=$(docker network inspect -f '{{range .IPAM.Config}}{{.Gateway}}{{end}}' bridge)

for _ in $(seq 1 60); do
  [ "$(py_probe spandan ollama 11434 2>/dev/null)" = OPEN ] && break; sleep 2
done
sleep 3

# 1. Control: an ordinary container reaches both canaries.
ctl() { docker run --rm --network "$1" spandan:v6 python -c "
import socket
try:
    socket.create_connection(('$2', $3), timeout=4).close(); print('OPEN')
except OSError:
    print('CLOSED')"; }
[ "$(ctl "${PROJECT}_outside" "$CANARY_IP" 8000)" = OPEN ] && pass "control: ordinary container reaches the canary ($CANARY_IP:8000)" \
  || fail "control: canary unreachable from an ordinary container; the probes below prove nothing"
[ "$(ctl bridge "$HOST_IP" "$CANARY_PORT")" = OPEN ] && pass "control: ordinary container reaches the host canary ($HOST_IP:$CANARY_PORT)" \
  || fail "control: host canary unreachable from an ordinary container"

# 2. What must work.
"${COMPOSE[@]}" exec -T spandan python -c "
import httpx; r = httpx.get('http://ollama:11434/api/version', timeout=10); r.raise_for_status(); print(r.json())" >/dev/null 2>&1 \
  && pass "app reaches Ollama at http://ollama:11434" || fail "app cannot reach Ollama"
for _ in $(seq 1 30); do
  code=$(curl -s -o /dev/null -w '%{http_code}' --noproxy '*' "http://127.0.0.1:${PORT}/" || true)
  [ "$code" != 000 ] && break; sleep 2
done
[ "$code" != 000 ] && pass "host reaches the app through the gateway on 127.0.0.1:${PORT} (HTTP $code)" \
  || fail "host cannot reach the app on 127.0.0.1:${PORT}"

# 3. What must not.
for target in "$CANARY_IP 8000 canary-on-other-network" "$HOST_IP $CANARY_PORT host-canary" "1.1.1.1 443 public-address" "8.8.8.8 53 public-dns"; do
  set -- $target
  [ "$(py_probe spandan "$1" "$2")" = CLOSED ] && pass "app (guard bypassed) cannot reach $3 $1:$2" || fail "app reached $3 $1:$2"
  [ "$(sh_probe ollama "$1" "$2")" = CLOSED ] && pass "ollama cannot reach $3 $1:$2" || fail "ollama reached $3 $1:$2"
done
[ "$("${COMPOSE[@]}" exec -T -e SPANDAN_EGRESS_GUARD=0 spandan python -c "
import socket
try:
    socket.getaddrinfo('registry.ollama.ai', 443); print('RESOLVED')
except OSError:
    print('NO')")" = NO ] && pass "app cannot resolve public names" || fail "app resolved a public name"
for svc in spandan ollama; do
  routes=$("${COMPOSE[@]}" exec -T "$svc" cat /proc/net/route | awk 'NR>1 && $2=="00000000"' | wc -l)
  [ "$routes" -eq 0 ] && pass "$svc has no default route" || fail "$svc has a default route"
done
[ "$(py_probe gateway ollama 11434)" = CLOSED ] && pass "gateway cannot reach Ollama" || fail "gateway reached Ollama"
"${COMPOSE[@]}" exec -T ollama ollama pull tinyllama >/dev/null 2>&1 && fail "runtime Ollama pulled a model" \
  || pass "runtime Ollama cannot download models"

[ "$FAIL" -eq 0 ] && echo "ALL PASSED" || echo "SOME CHECKS FAILED"
exit "$FAIL"
