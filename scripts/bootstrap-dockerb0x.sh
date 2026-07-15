#!/usr/bin/env bash
# Idempotent dockerb0x setup for the fronius-collector CI/CD pipeline.
# Re-runnable: detects existing installations and skips them.
#
# Usage:
#   sudo ./scripts/bootstrap-dockerb0x.sh <gitlab-registration-token>
#
# What it does:
#   1. Creates the `deploy` user (if missing) and adds to docker group
#   2. Clones the fronius-collector repo to /home/deploy/fronius-collector
#   3. Writes a placeholder .env (you must edit it with real secrets)
#   4. Installs gitlab-runner (apt) and registers it with the project
#   5. Adds gitlab-runner to the docker group so jobs can use the host daemon
#   6. Starts (or restarts) the runner systemd service
#
# Requirements: must run as root (sudo). GitLab must be reachable as
# http://mediabox:8929 from dockerb0x.

set -euo pipefail

if [[ $EUID -ne 0 ]]; then
  echo "Must run as root: sudo $0 <token>" >&2
  exit 1
fi

REG_TOKEN="${1:?usage: $0 <gitlab-registration-token>}"
GITLAB_URL="${GITLAB_URL:-http://mediabox:8929}"
RUNNER_NAME="dockerb0x-shell"
REPO_PATH="/home/deploy/fronius-collector"
REPO_URL="http://mediabox:8929/chris/fronius-collector.git"

log() { printf '[bootstrap %s] %s\n' "$(date -u +%H:%M:%S)" "$*"; }

# --- 1. deploy user + docker group ---
if ! id deploy &>/dev/null; then
  log "Creating deploy user"
  useradd -m -s /bin/bash deploy
fi
usermod -aG docker deploy

# --- 2. Clone repo ---
if [[ ! -d "$REPO_PATH" ]]; then
  log "Cloning repo to $REPO_PATH"
  sudo -u deploy git clone "$REPO_URL" "$REPO_PATH"
fi
cd "$REPO_PATH"
sudo -u deploy git config --global --add safe.directory "$REPO_PATH"

# --- 3. Placeholder .env (user must edit) ---
if [[ ! -f "$REPO_PATH/.env" ]]; then
  log "Writing placeholder .env (edit before first deploy)"
  cat > "$REPO_PATH/.env" <<'EOF'
# Fronius Collector — environment for the docker compose stack.
# Edit these values for your installation.

FRONIUS_INVERTER_HOST=fronius
FRONIUS_INVERTER_USE_HTTPS=false
FRONIUS_INVERTER_VERIFY_SSL=false
FRONIUS_INVERTER_DEVICE_ID=1

INFLUX_URL=http://dockerb0x:8086
INFLUX_TOKEN=replace-me
INFLUX_ORG=org
INFLUX_BUCKET=fronius

POLLING_INTERVAL=10
TAG_SOURCE=SymoGEN24
TAG_SITE=home
TAGS=location=home,env=prod

GRID_PRICE_PER_KWH=0.30
FEEDIN_PRICE_PER_KWH=0.08
CURRENCY=EUR

WEATHER_LOCATION=Kranichfeld
TZ=Europe/Berlin
EOF
  chown deploy:deploy "$REPO_PATH/.env"
  chmod 600 "$REPO_PATH/.env"
  log "WARNING: edit $REPO_PATH/.env with real secrets before running the pipeline"
fi

# 4. Install gitlab-runner ---
if ! command -v gitlab-runner &>/dev/null; then
  log "Installing gitlab-runner"
  curl -fsSL https://packages.gitlab.com/install/repositories/runner/gitlab-runner/script.deb.sh | bash
  apt-get install -y --no-install-recommends gitlab-runner
fi

# --- 4b. Move docker data-root to /home (small / partition) ---
if ! grep -q '"data-root"' /etc/docker/daemon.json 2>/dev/null; then
  log "Configuring docker data-root at /home/docker-data"
  mkdir -p /etc/docker
  cat > /etc/docker/daemon.json <<'EOF'
{
"data-root": "/home/docker-data"
}
EOF
  if [[ -d /var/lib/docker && ! -L /var/lib/docker ]]; then
    log "Migrating existing /var/lib/docker to /home/docker-data (one-time move)"
    systemctl stop docker containerd 2>/dev/null || true
    mkdir -p /home/docker-data
    cp -a /var/lib/docker/. /home/docker-data/
    mv /var/lib/docker /var/lib/docker.old
    systemctl start containerd docker
  fi
fi

# --- 5. Register runner (idempotent: remove existing first if present) ---
# Note: newer GitLab Runner versions require tags to be set via the API
# after register, not via --tag-list on the register command.
if gitlab-runner list 2>/dev/null | grep -q "$RUNNER_NAME"; then
  log "Removing existing runner registration: $RUNNER_NAME"
  gitlab-runner unregister --name "$RUNNER_NAME" || true
fi

log "Registering runner: $RUNNER_NAME"
gitlab-runner register --non-interactive \
  --url "$GITLAB_URL" \
  --token "$REG_TOKEN" \
  --executor shell \
  --description "$RUNNER_NAME"

# --- 6. docker group + service restart ---
usermod -aG docker gitlab-runner
systemctl enable gitlab-runner
systemctl restart gitlab-runner

# --- 7. Patch tags via API (newer runner versions) ---
log "Setting runner tags via API"
RUNNER_ID=$(gitlab-runner list 2>/dev/null | awk -v name="$RUNNER_NAME" '$1==name {print $2}' | sed -E 's/^Token=//' | head -c 10)
# Discover runner ID via API (more reliable)
RUNNER_ID=$(curl -fsS -H "PRIVATE-TOKEN: $REG_TOKEN" "$GITLAB_URL/api/v4/runners?per_page=20" \
  | python3 -c "import sys,json; rs=json.load(sys.stdin); print([r['id'] for r in rs if r.get('description')=='$RUNNER_NAME' or r.get('name')=='$RUNNER_NAME'][0])" 2>/dev/null || echo "")

if [[ -n "$RUNNER_ID" ]]; then
  curl -fsS -X PUT \
    -H "PRIVATE-TOKEN: $REG_TOKEN" \
    -H "Content-Type: application/json" \
    -d "{\"tag_list\":[\"dockerb0x\",\"shell\"],\"run_untagged\":false,\"description\":\"$RUNNER_NAME\"}" \
    "$GITLAB_URL/api/v4/runners/$RUNNER_ID" >/dev/null
  log "Tags set on runner $RUNNER_ID"
else
  log "WARNING: could not look up runner ID; set tags manually in GitLab UI"
fi

systemctl status gitlab-runner --no-pager | head -5
echo
log "Bootstrap complete."
log "Verify in GitLab: Project > Settings > CI/CD > Runners"
log "Next: edit $REPO_PATH/.env, then push to dashboard branch to trigger the pipeline."