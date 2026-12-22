#!/bin/sh
# Runs fleetcheck against the lab twice: once expecting a pass, once expecting a failure.
set -eu
cd "$(dirname "$0")/.."
fleetcheck=.venv/bin/fleetcheck

docker compose -f lab/compose.yml up -d --force-recreate

echo
echo "== web2 takes 5 seconds to start, so wait for it"
"$fleetcheck" -i lab/inventory.yml -c lab/checks.yml --wait 30

echo
echo "== now with a dead host and the wrong release"
status=0
"$fleetcheck" -i lab/inventory.yml -c lab/checks-broken.yml || status=$?
echo
echo "exit code: $status"
[ "$status" -eq 1 ] || { echo "expected exit code 1" >&2; exit 1; }
