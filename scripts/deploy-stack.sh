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

if [ "$INFLUX_URL" = "http://influxdb2:8086" ]; then
    echo "Canonical stack: bringing up collector + dashboard + aggregator + influxdb2"
    docker compose -p fronius-collector -f docker-compose.yaml -f docker-compose.influx.yaml up -d --remove-orphans --build --force-recreate
else
    echo "Remote host (INFLUX_URL=$INFLUX_URL): bringing up only collector + dashboard"
    docker compose -p fronius-collector -f docker-compose.yaml up -d --remove-orphans --build --force-recreate
fi

docker compose -p fronius-collector ps
