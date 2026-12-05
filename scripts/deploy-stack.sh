#!/bin/bash
# Bring up the Fronius stack. Behavior depends on the .env:
#   - If INFLUX_URL points at the local influxdb2 service (canonical host),
#     bring up collector + dashboard + aggregator + influxdb2.
#   - If INFLUX_URL points at a remote IP (parity host), bring up only
#     collector + dashboard. InfluxDB and aggregator are NOT recreated
#     on every deploy on remote hosts.

set -e
cd "$(dirname "$0")/.."

# Load .env (strip comments and blank lines, export everything)
set -a
. ./.env
set +a

# Tell the dashboard exactly which commit is deployed (shown in System Status),
# instead of it asking GitHub for the latest commit at startup.
GIT_COMMIT="${GIT_COMMIT:-$(git rev-parse HEAD 2>/dev/null || true)}"
GIT_BRANCH="${GIT_BRANCH:-$(git rev-parse --abbrev-ref HEAD 2>/dev/null || true)}"
export GIT_COMMIT GIT_BRANCH
echo "Deploying ${GIT_BRANCH:-unknown branch} @ ${GIT_COMMIT:-unknown commit}"

if [ "$INFLUX_URL" = "http://influxdb2:8086" ]; then
    echo "Canonical stack: bringing up collector + dashboard + aggregator + influxdb2"
    docker compose -p fronius-collector -f docker-compose.yaml -f docker-compose.influx.yaml up -d --remove-orphans --build --force-recreate
else
    echo "Remote host (INFLUX_URL=$INFLUX_URL): bringing up only collector + dashboard"
    docker compose -p fronius-collector -f docker-compose.yaml up -d --remove-orphans --build --force-recreate
fi

docker compose -p fronius-collector ps
