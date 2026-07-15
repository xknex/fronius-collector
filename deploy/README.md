# Fronius Collector — dockerb0x deployment guide

This is the one-time setup for running the Fronius Collector CI/CD pipeline
on dockerb0x (the host that runs the actual docker stack).

## What this is

- **Source of truth:** GitLab at `http://mediabox:8929/chris/fronius-collector`
- **CI/CD engine:** GitLab CI, shell executor
- **Runner host:** `dockerb0x` (this machine)
- **Image strategy:** local build only (no registry). Runner runs
  `docker compose build && docker compose up -d` directly against the host
  docker daemon.
- **Trigger:** every push to `dashboard` branch, plus manual `Run pipeline`
  from GitLab UI.

## One-time setup

The easiest path is to run `scripts/bootstrap-dockerb0x.sh` from the repo
on dockerb0x, with a GitLab runner registration token:

```bash
sudo ./scripts/bootstrap-dockerb0x.sh glrt-YOUR-REGISTRATION-TOKEN
```

The script is idempotent — re-running it is safe. It will:

1. Create the `deploy` user (if missing) and add to the docker group
2. Clone the repo to `/home/deploy/fronius-collector`
3. Write a placeholder `.env` (you must edit it before the first deploy)
4. Install `gitlab-runner` (apt)
5. Register the runner with the project
6. Add `gitlab-runner` to the docker group (so jobs can use the host daemon)
7. Set the runner tags via the GitLab API (`dockerb0x`, `shell`)
8. Start the runner systemd service

## Getting a registration token

1. Open `http://mediabox:8929/chris/fronius-collector/-/runners/new`
2. GitLab shows a registration token (expires in 1 hour, one-time use)
3. Copy it and paste it as the argument to `bootstrap-dockerb0x.sh`

Alternatively: Project → Settings → CI/CD → Runners → "New project runner".

## Editing the .env

After bootstrap completes, edit `/home/deploy/fronius-collector/.env`:

```bash
sudo -u deploy -H bash -c '$EDITOR /home/deploy/fronius-collector/.env'
```

Required values (see `example.env` in the repo for full reference):

- `FRONIUS_INVERTER_HOST` — hostname or IP of your Fronius inverter
- `INFLUX_TOKEN` — admin token for InfluxDB
- `WEATHER_LOCATION` — location string for `wttr.in` (dashboard header)
- `TZ` — timezone, e.g. `Europe/Berlin`

## Why shell executor (not docker executor)?

The compose stack runs against dockerb0x's own docker daemon. If the runner
used the `docker` executor, every job would spin up a fresh container,
which makes `docker compose build && up -d` awkward (the host daemon is
not the job's daemon).

Shell executor runs jobs directly as the `gitlab-runner` user on the host,
which is in the docker group — so the runner can invoke `docker compose`
naturally.

**Security note:** the `gitlab-runner` user effectively has docker root
access on dockerb0x. Only run trusted CI jobs here.

## Verifying the runner

After setup:

```bash
sudo gitlab-runner list
# Should show dockerb0x-shell with status "online"

sudo journalctl -u gitlab-runner -f
# Stream of runner log messages
```

In GitLab UI: `chris/fronius-collector` → Settings → CI/CD → Runners.
The runner should appear with a green dot, tags `dockerb0x, shell`.

## Triggering the pipeline

### Automatic

Push to the `dashboard` branch:

```bash
git push gitlab dashboard
```

(or `git push origin dashboard` if `origin` is your GitLab remote)

### Manual

GitLab UI → `chris/fronius-collector` → CI/CD → Pipelines → "Run pipeline"
→ branch: `dashboard` → "Run pipeline".

## How a deploy works

1. Pipeline pulls the latest commit to `/home/deploy/fronius-collector`
2. `test` stage: runs `pytest -q` against the repo (2 smoke tests)
3. `deploy` stage: `docker compose -p fronius-collector build && up -d`
   - The fixed project name `fronius-collector` reuses the existing
     InfluxDB volumes (`fronius-collector_influxdb2-data`).
4. Pipeline polls `http://localhost:8080/api/health` for up to 30s.
5. Pipeline succeeds if dashboard reports `{"status":"ok",...}`.

If the health check fails, the deploy step exits 1 and the pipeline
fails. Inspect the runner logs:

```bash
sudo journalctl -u gitlab-runner -n 200
```

## Volume persistence

The InfluxDB volume `fronius-collector_influxdb2-data` is what holds all
your historical data. To preserve it across re-deployments, the compose
project name must stay `fronius-collector` (it is, see `.gitlab-ci.yml`).

If you ever need to move the stack to a new host:

```bash
# On the old host: backup the volume
docker run --rm -v fronius-collector_influxdb2-data:/data -v $(pwd):/backup \
  alpine tar czf /backup/influxdb-backup.tgz /data

# On the new host: restore
docker volume create fronius-collector_influxdb2-data
docker run --rm -v fronius-collector_influxdb2-data:/data -v $(pwd):/backup \
  alpine tar xzf /backup/influxdb-backup.tgz -C /
```

## Disk layout and Docker data-root

`dockerb0x` has a small root partition (12.6 GB) and a large `/home`
partition (100 GB). The `bootstrap-dockerb0x.sh` script configures
Docker to use `/home/docker-data` as its data root (via
`/etc/docker/daemon.json`'s `data-root` key). All images, overlay2
layers, volumes, network state, and the InfluxDB data live there.

If `/` fills up again:

```bash
# Prune dangling images + stopped containers
docker image prune -f
docker container prune -f

# Aggressive: remove all unused images (only safe if you know what's not needed)
docker image prune -af
```

To see where your space went:

```bash
docker system df -v
du -sh /home/docker-data/{image,overlay2,volumes,buildkit}/* 2>/dev/null | sort -rh | head
```

## Disk hygiene

`/home` has ~85 GB free; `/` is small (~7-8 GB free after a clean state).
The fronius image build needs ~700 MB free on `/` for the build context
upload and intermediate layers. If disk is critically low before a build,
the pipeline will fail with "No space left on device". Fix: prune, then
push again to retry.

## Rotating the GitHub mirror

The GitHub repo `xknex/fronius-collector` is dormant. To ship a new
release there, from the GitLab working copy:

```bash
git remote add github https://github.com/xknex/fronius-collector.git
git push github dashboard
```

(Add `-u github dashboard` on first push to set upstream.)