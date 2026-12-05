# Fronius GEN24 Data Collector 

A dockerized Python application for real-time data collection from Fronius GEN24 inverters, with local InfluxDB storage and an interactive web dashboard for visualization. 

<img src="frocol.png" width="512" height="256" alt="Fronius Collector">

**This project is aimed at people who don't want to share their solar production and consumption data with external services provided by the hardware vendor. The collected data is stored persistently on your local infrastructure and visualized through an integrated interactive dashboard or Grafana.**

---

## 📌 Overview

This project includes three main components:

1. **Collector Service** - Collects real-time energy data from Fronius GEN24 inverters via HTTP API and writes it to local InfluxDB every 10 seconds.
2. **Dashboard Service** - A modern web interface (FastAPI backend) displaying real-time metrics, 24-hour power flow charts, 7-day grid economics analysis, and interactive system status monitoring.
3. **Aggregator Service** - A daily job (default 00:15 local time) that pre-computes daily, weekly, monthly, and annual energy totals and peak power values from the raw 10-second data. The dashboard reads these aggregated measurements instead of millions of raw points, keeping queries fast at any time scale.

### Key Features

- **Real-Time Data Collection** - Fetches live data from Fronius inverters via HTTP API.
- **InfluxDB Integration** - Sends data to InfluxDB for time-series storage and analysis.
- **Interactive Web Dashboard** - Modern dark-themed UI with real-time charts and system monitoring.
- **Pre-Aggregated Rollups** - Daily/weekly/monthly/annual measurements for fast long-range queries.
- **Colorized Terminal Output** - Immediate visual feedback with color-coded metrics.
- **Comprehensive Logging** - Detailed logs to file for troubleshooting.
- **Battery & Grid Metrics** - SOC, charging/discharging power, grid import/export tracking.
- **Environment-Based Configuration** - Flexible setup via `.env` file.
- **Auto-Refresh Data** - Dashboard updates automatically (30s metrics, 60s charts, 5m analytics).
- **System Health Monitoring** - Database latency, API status, memory usage, uptime tracking.

---

## 🛠️ System Architecture

The project runs four Docker services, split across two Compose files:

| Service | Container | Purpose | Port | Compose file |
|---------|-----------|---------|------|--------------|
| **collector** | `fronius-collector-beta` | Polls Fronius inverter & writes raw 10-second points to InfluxDB | - | `docker-compose.yaml` |
| **dashboard** | `fronius-dashboard` | FastAPI backend + web UI | 8080 | `docker-compose.yaml` |
| **aggregator** | `fronius-aggregator` | Pre-computes daily/weekly/monthly/annual rollups (backfills on startup, then daily at 00:15 by default) | - | `docker-compose.influx.yaml` |
| **influxdb2** | `fronius-influxdb` | Time-series database | 8086 | `docker-compose.influx.yaml` |

All three Python services are built from the same image (`Dockerfile`); they differ only in the command they run.

There are two ways to deploy:

- **Canonical host (full stack):** runs all four services, using both Compose files. `.env` sets `INFLUX_URL=http://influxdb2:8086`.
- **Remote / parity host:** runs only `collector` + `dashboard` from `docker-compose.yaml` and writes to the canonical host's InfluxDB. `.env` sets `INFLUX_URL` to that host's address, e.g. `http://192.168.1.50:8086`.

`scripts/deploy-stack.sh` reads `INFLUX_URL` from `.env` and picks the right mode automatically.

---

## 📦 Prerequisites

- **Docker Engine and Docker Compose**
- **Fronius Inverter** (GEN24 or compatible model)
- **InfluxDB 2.x** (included in `docker-compose.influx.yaml`, or use an existing instance)
  - An existing bucket (e.g., "fronius")
  - An existing Access Token with write privileges
- **Network Access**:
  - Between collector and Fronius inverter (port 80/443)
  - Between collector and InfluxDB server (port 8086)
  - To dashboard web UI (port 8080)

## 🛠️ Installing Requirements for Docker Compose (Linux)

To use Docker Compose, ensure **Docker Engine** and **Docker Compose** are installed on your system. Below are installation instructions for popular Linux distributions:

---

### ✅ Debian/Ubuntu

```bash
# Update package index
sudo apt update

# Install dependencies
sudo apt install -y apt-transport-https ca-certificates curl software-properties-common

# Add Docker's official GPG key
curl -fsSL https://download.docker.com/linux/ubuntu/gpg | sudo gpg --dearmor -o /usr/share/keyrings/docker.gpg

# Add Docker repository
echo "deb [arch=$(dpkg --print-architecture) signed-by=/usr/share/keyrings/docker.gpg] https://download.docker.com/linux/ubuntu $(lsb_release -cs) stable" | sudo tee /etc/apt/sources.list.d/docker.list > /dev/null

# Update package index again
sudo apt update

# Install Docker Engine and the Docker Compose v2 plugin
sudo apt install -y docker-ce docker-ce-cli containerd.io docker-compose-plugin
```

> On Debian, replace `linux/ubuntu` with `linux/debian` in both URLs above.

---

### ✅ Arch Linux

```bash
# Install Docker and Docker Compose using pacman
sudo pacman -S docker docker-compose
```

---

### ✅ Fedora

```bash
# Add Docker's official repository
sudo dnf -y install dnf-plugins-core
sudo dnf config-manager --add-repo https://download.docker.com/linux/fedora/docker-ce.repo

# Install Docker Engine and the Docker Compose v2 plugin
sudo dnf install -y docker-ce docker-ce-cli containerd.io docker-compose-plugin
```

---

### ✅ General Post-Installation Steps

After installation:

1. **Start and enable Docker service**:
   ```bash
   sudo systemctl start docker
   sudo systemctl enable docker
   ```

2. **Add your user to the `docker` group** (to avoid using `sudo`):
   ```bash
   sudo usermod -aG docker $USER
   ```
   > Log out and back in, or run `newgrp docker` to apply group changes.

3. **Verify installation**:
   ```bash
   docker --version
   docker compose version
   ```

---

### 📌 Notes

- Ensure your system is up to date before installing.
- If using a different Linux distribution, refer to the [official Docker documentation](https://docs.docker.com/engine/install/).

### 🔧 Configuration Details

The containers are configured at runtime with environment variables, best declared in a `.env` file. See [Step 2](#-step-2-create-and-configure-the-env-file) for the full list.

## 📊 Data Structure

### Raw measurements (written by the collector every `POLLING_INTERVAL` seconds)

Each poll writes one point to the measurement `fronius_clean`. It carries the tags `source` (`TAG_SOURCE`), `site` (`TAG_SITE`) and any extra `TAGS`, plus a `<field>_unit` tag for each field.

| Field Name                  | Description                                 | Unit | Data Type |
|-----------------------------|---------------------------------------------|------|-----|
| `Battery_SOC`               | Battery state of charge                     | %    | float     |
| `Battery_Charging`          | Current battery charging power              | kW   | float     |
| `Battery_Discharging`       | Current battery discharging power           | kW   | float     |
| `Solar_Produced_Current`    | Current solar production                    | kW   | float     |
| `Consumption_Current`       | Current energy consumption                  | kW   | float     |
| `Grid_Consumption_Current`  | Current grid import                         | kW   | float     |
| `Grid_FeedIn_Current`       | Current grid export                         | kW   | float     |
| `Grid_FeedIn_Total`         | Total energy exported to grid               | kWh  | float     |
| `Grid_Consumption_Total`    | Total energy consumed from grid             | kWh  | float     |
| `Consumption_Total`         | Total energy consumed by site               | kWh  | float     |
| `Solar_Produced_Total`      | Total energy produced by solar              | kWh  | float     |
| `Autonomy_Percentage`       | Percentage of energy self-sufficiency       | %    | float     |
| `Logged_At`                 | Timestamp of data collection                | s    | int       |

### Aggregated measurements (written by the aggregator service, once per day at `AGGREGATION_SCHEDULE_HOUR:AGGREGATION_SCHEDULE_MINUTE`)

| Measurement                | Granularity             | What it stores                                                      |
|----------------------------|-------------------------|---------------------------------------------------------------------|
| `<prefix>_daily`           | One point per day       | Day totals (consumption, grid import/export, solar), peak power     |
| `<prefix>_weekly`          | One point per ISO week  | Same as daily, summed across the week                               |
| `<prefix>_monthly`         | One point per month     | Same as daily, summed across the month                             |
| `<prefix>_annual`          | One point per year      | Same as daily, summed across the year                              |

`<prefix>` defaults to `fronius_agg` and is configurable via `AGGREGATION_MEASUREMENT_PREFIX`. The Grid Economics and Grid Balance panels read these rollups, so their long-range views stay fast no matter how many years of raw 10-second data you've accumulated. The Power Flow chart, Today's Statistics and the Monthly Summary query the raw `fronius_clean` data directly, downsampled or with `spread()`.

On startup, the aggregator backfills any missing daily points and rollups from the raw data, then waits for the daily schedule. To run only the backfill and exit, use:

```bash
docker compose -p fronius-collector -f docker-compose.yaml -f docker-compose.influx.yaml \
  run --rm aggregator python /app/aggregator.py --backfill-only
```

Set `AGG_DEBUG=true` for verbose aggregator logging.

---

## 📁 Logging

- **Log File**: the collector writes `/app/logs/collector.log` inside the container, which is mounted to `./logs/collector.log` on the host.
- **Rotation**: the file is rotated at 10 MB (about 6 days at a 10 s interval), keeping 5 old files as `collector.log.1` … `collector.log.5`. Configure with `COLLECTOR_LOG_MAX_BYTES` and `COLLECTOR_LOG_BACKUP_COUNT`.
- **Content**: Includes script start/end, HTTP requests, data collection, and errors.
- **Secrets**: the configuration dump printed at startup redacts `INFLUX_TOKEN`.
- **Console**: the collector runs with `-v` (verbose summary line per poll) by default; add `--no-color` to disable ANSI colors.
- **Example Log Entry**:

```
[2025-10-17/08:29:20] Solar=3.37 | Load=1.41 | Grid+0.03/-0.00kW | SOC=10.40% | Batt+1.87/-0.00kW | Auto=100.00% | ConsTot=2115.04kWh | GridConsTot=535.56kWh | GridFeedTot=2115.04kWh
[2025-10-17/08:29:30] Solar=3.37 | Load=1.42 | Grid+0.01/-0.00kW | SOC=10.40% | Batt+1.90/-0.00kW | Auto=100.00% | ConsTot=2115.04kWh | GridConsTot=535.56kWh | GridFeedTot=2115.04kWh
[2025-10-17/08:29:40] Solar=3.37 | Load=1.43 | Grid+0.00/-0.00kW | SOC=10.50% | Batt+1.89/-0.00kW | Auto=99.75% | ConsTot=2115.04kWh | GridConsTot=535.56kWh | GridFeedTot=2115.04kWh
[2025-10-17/08:29:50] Solar=3.37 | Load=1.42 | Grid+0.00/-0.00kW | SOC=10.50% | Batt+1.89/-0.00kW | Auto=100.00% | ConsTot=2115.04kWh | GridConsTot=535.56kWh | GridFeedTot=2115.04kWh
```

---

## 🛠️ Building and Using the Docker Image Locally

This section provides step-by-step instructions for **building** and **running** the `fronius-collector` Docker image using the provided `Dockerfile`, `.env` file, and `docker-compose.yaml`. It also includes notes on configuration, improvements, and potential issues.

---

### 📦 Prerequisites

Before proceeding, ensure the following tools are installed:

- **Docker Engine** (https://docs.docker.com/engine/install/)
- **Docker Compose** (https://docs.docker.com/compose/install/)

You can verify the installation with:

```bash
docker --version
docker compose version
```

---

### 🧱 Step 1: Get the Code

```bash
# Clone the repository
git clone https://github.com/xknex/fronius-collector.git

# Navigate to the project directory
cd ./fronius-collector
```

You don't need to build a Docker image by hand. Step 3 builds it from the included `Dockerfile` automatically.

---
### 📁 Step 2: Create and Configure the `.env` File

Create a `.env` file in the project directory and customize the values according to your setup. The canonical list lives in `example.env`; here's the full set:

```env
# Fronius Inverter Configuration
FRONIUS_INVERTER_HOST=192.168.1.100          # IP or hostname of your Fronius inverter
FRONIUS_INVERTER_USE_HTTPS=false             # Use HTTPS (typically false on local network)
FRONIUS_INVERTER_VERIFY_SSL=false            # Verify SSL certificates
FRONIUS_INVERTER_DEVICE_ID=1                 # Device ID (usually 1)

# InfluxDB Configuration
INFLUX_URL=http://influxdb2:8086             # InfluxDB URL (use 'influxdb2' for docker-compose)
INFLUX_TOKEN=your_influxdb_token_here        # InfluxDB API token
INFLUX_ORG=org                               # InfluxDB organization name
INFLUX_BUCKET=fronius                        # InfluxDB bucket name

# Collection & Tagging
POLLING_INTERVAL=10                          # Seconds between data collection (default: 10)
TAG_SOURCE=SymoGEN24                         # Source tag for data identification
TAG_SITE=home                                # Site tag (useful for multi-site setups)

# Optional: Additional custom tags
TAGS=location=garage,env=prod

# Economics / Pricing (used by the dashboard's Grid Economics chart)
GRID_PRICE_PER_KWH=0.30                      # Grid import price per kWh
FEEDIN_PRICE_PER_KWH=0.06                    # Feed-in tariff per kWh exported
CURRENCY=EUR                                 # EUR, USD, GBP, CHF, ...

# Aggregator Service (optional, see Data Structure section)
AGGREGATION_SCHEDULE_HOUR=0                  # Hour of day to run aggregation (local time)
AGGREGATION_SCHEDULE_MINUTE=15               # Minute of that hour
AGGREGATION_MEASUREMENT_PREFIX=fronius_agg   # Prefix for aggregated measurements

# Weather widget (optional; drives the header weather display)
WEATHER_LOCATION=Berlin                      # Any wttr.in location string

# Battery runtime projection (optional; capacity of your battery in kWh)
BATTERY_CAPACITY_KWH=5.12

# Dashboard CORS (optional; comma-separated origins allowed to call the API
# from other web apps. The dashboard's own page doesn't need this.)
CORS_ORIGINS=http://192.168.1.50:8080,http://myhost.lan:8080

# Timezone (optional; defaults to UTC)
TZ=Europe/Berlin
```

Less common optional variables:

| Variable | Default | Purpose |
|----------|---------|---------|
| `AGG_DEBUG` | off | `true` enables verbose aggregator logging |
| `GIT_REPO` | `xknex/fronius-collector` | GitHub repo shown in the dashboard's System Status |
| `GIT_BRANCH` | *(set by deploy)* | Branch shown in System Status. `scripts/deploy-stack.sh` sets it to the deployed branch; defaults to `dashboard` |
| `GIT_COMMIT` | *(set by deploy)* | Commit shown in System Status. `scripts/deploy-stack.sh` sets it to the deployed commit; if empty, it's fetched from the GitHub API at startup |
| `GIT_AUTO_FETCH_COMMIT` | `true` | Set `false` to skip that GitHub API lookup (e.g. on hosts without internet access) |
| `BUILD_TIME` | *(from image)* | Overrides the build timestamp the image records in `/app/.build_time` |
| `DASHBOARD_PORT` | `8080` | Port the dashboard listens on inside the container |
| `COLLECTOR_LOG_MAX_BYTES` | `10485760` (10 MB) | Rotate `collector.log` when it would exceed this size; `0` disables rotation |
| `COLLECTOR_LOG_BACKUP_COUNT` | `5` | Number of rotated logs to keep (`collector.log.1` is the newest) |

> `.env` holds live credentials. It and every `.env.*` variant are ignored by git and excluded from the Docker build context; only `example.env` is committed.

> **⚠️ Important**: Replace placeholder values with your actual InfluxDB token and Fronius inverter IP/hostname.

To get your InfluxDB token:
1. Log in to your InfluxDB UI (http://localhost:8086)
2. Navigate to **API Tokens** section
3. Generate a new token with write access to your bucket

---

### 🚀 Step 3: Run the Services with Docker Compose

Once the `.env` file is set up, start the stack. The simplest way is the deploy script, which picks the right Compose files based on `INFLUX_URL`:

```bash
sh scripts/deploy-stack.sh
```

Or run Compose directly:

```bash
# Full stack: collector + dashboard + aggregator + influxdb2
# (.env: INFLUX_URL=http://influxdb2:8086)
docker compose -p fronius-collector -f docker-compose.yaml -f docker-compose.influx.yaml up -d --build

# Collector + dashboard only, writing to an existing InfluxDB elsewhere
# (.env: INFLUX_URL=http://<influx-host>:8086)
docker compose -p fronius-collector -f docker-compose.yaml up -d --build
```

> ⚠️ A plain `docker compose up -d` uses only `docker-compose.yaml`, so it starts **just the collector and dashboard**: no InfluxDB and no aggregator.

This builds the image from the included `Dockerfile` (using the current directory as the build context) and starts:

- **collector**: `fronius-collector-beta` container, polls the inverter and writes raw 10-second data to InfluxDB.
- **dashboard**: `fronius-dashboard` container, FastAPI backend serving the web UI on port 8080.
- **aggregator** *(full stack only)*: `fronius-aggregator` container, backfills and then daily pre-computes the rollups used by the dashboard's long-range charts.
- **influxdb2** *(full stack only)*: `fronius-influxdb` container, the time-series database (port 8086), with data in the `influxdb2-data` and `influxdb2-config` volumes.

> 📌 Keep the project name `-p fronius-collector`. The InfluxDB volumes are named after it, so a different project name would start with an empty database.

> 📌 If you bring your own InfluxDB, use the collector + dashboard command and point `INFLUX_URL` at it. To also run the aggregator against an external InfluxDB, start just that service: `docker compose -p fronius-collector -f docker-compose.yaml -f docker-compose.influx.yaml up -d --build collector dashboard aggregator`.

> **If your ./logs directory is not created automatically, there could be a permission problem, which has been observed on Windows environments. You can create it manually inside the `fronius-collector` directory.**
---

### 📊 Step 4: Access Dashboard & Verify Services

**Dashboard Access:**
- Open your browser and navigate to: **http://localhost:8080**
- You should see the Fronius Energy Dashboard with real-time metrics and charts

**Verify Data Collection:**
- Log in to InfluxDB at **http://localhost:8086** (if using the included service)
- Use the Data Explorer to check written data in your 'fronius' bucket
- Logs are stored in `./logs/collector.log`

Check collector logs:
```bash
docker logs -f fronius-collector-beta
```

Check dashboard logs:
```bash
docker logs -f fronius-dashboard
```

Check aggregator logs:
```bash
docker logs -f fronius-aggregator
```

---

## 📊 Dashboard Features

The web dashboard provides real-time monitoring and analysis:

### Real-Time Metrics (5 Cards)
- **Solar Production** - Current kW from panels
- **Consumption** - Current home consumption in kW
- **Grid Load** - Current grid feed-in vs. import in kW
- **Battery SOC** - Current battery state of charge (%), with a projected time until the battery reaches 5% while discharging (uses `BATTERY_CAPACITY_KWH`)
- **Autonomy** - Current self-sufficiency percentage (%)

Each metric shows dynamic status indicators (Active/Idle, Charging/Discharging, etc.)

### Charts & Panels
1. **Power Flow** - Line chart of solar production vs consumption over a selectable time range (24h, 7d, 1 month, 1 year).
2. **Grid Economics** - Bar chart comparing daily import costs vs export income. Uses `GRID_PRICE_PER_KWH`, `FEEDIN_PRICE_PER_KWH` and `CURRENCY` from `.env`.
3. **Grid Balance** - Bar chart of grid import vs export over a selectable range.
4. **Today's Statistics** - Today's production, consumption, grid import/export, and net daily earnings or cost.
5. **Monthly Summary** - Solar production, grid export, grid import, and self-consumption for the current calendar month.
6. **System Status** - AC power, AC voltage, grid frequency, battery temperature, and inverter device status, read live from the inverter.

### System Monitoring
- **Status Indicator** - Click the status indicator in the header to open the system details modal (DB latency, API latency, memory usage, uptime, build time, deployed git commit).
- **Inverter Reachability** - Periodic check via `/api/inverter/health` that the Fronius inverter is reachable.
- **Weather Widget** - Local weather in the dashboard header, driven by `WEATHER_LOCATION` and fetched from `wttr.in`. Click it for the full 3-day forecast.

### Auto-Refresh Intervals
- Metric cards: **30 seconds**
- Power-flow chart, inverter health, battery projection: **60 seconds**
- Today's stats, grid balance: **2 minutes**
- Grid economics, Monthly Summary: **5 minutes**
- Weather: **10 minutes**
- Health check: **On-demand** (click status indicator)

---

## 📡 Dashboard API Endpoints

The dashboard backend (FastAPI, defined in `dashboard/app.py`) exposes the following REST API endpoints:

| Endpoint | Method | Purpose |
|----------|--------|---------|
| `/` | GET | Serves the dashboard HTML UI |
| `/favicon.svg`, `/logo.png` | GET | Static assets for the UI |
| `/api/health` | GET | System status, DB latency, API latency, memory usage, build and git info |
| `/api/data/current` | GET | Current real-time metrics (latest values) |
| `/api/data/power` | GET | Time-range power data, query `range=24h\|7d\|1month\|1year` |
| `/api/data/24h` | GET | 24-hour aggregated data for the power-flow chart |
| `/api/data/7d` | GET | 7-day daily grid import costs and export income |
| `/api/data/today` | GET | Today's energy statistics (totals) |
| `/api/data/monthly` | GET | Current month's totals (Monthly Summary card) |
| `/api/data/economics` | GET | Economics over a selectable range (`range=7d`) |
| `/api/data/balance` | GET | Grid balance over a selectable range (`range=7d`) |
| `/api/weather` | GET | Current weather for `WEATHER_LOCATION` |
| `/api/weather/full` | GET | Full wttr.in report with 3-day forecast (plain text) |
| `/api/battery/projection` | GET | Current SOC, recent discharge rate, and ETA until 5% SOC |
| `/api/inverter/health` | GET | Reachability check and live status values from the Fronius inverter |
| `/api/config/timezone` | GET | Reports the dashboard's configured timezone |
| `/api/config/economics` | GET | Reports `GRID_PRICE_PER_KWH`, `FEEDIN_PRICE_PER_KWH`, `CURRENCY` |
| `/api/debug/timezone` | GET | UTC vs. local time diagnostics |

**Example Health Check Response:**
```json
{
  "status": "ok",
  "service": "fronius-dashboard",
  "influxdb": "connected",
  "db_latency": 12,
  "api_latency": 1,
  "memory_usage": 45,
  "uptime": 86400,
  "timezone": "Europe/Berlin",
  "build_time": "2026-10-24T12:37:57Z",
  "git_commit": "64c3883",
  "git_branch": "main",
  "git_commit_full": "64c3883b049ea9ff6b55a0de4d2d0730f385f539",
  "git_repo": "xknex/fronius-collector",
  "timestamp": "2026-10-24T14:40:00.123456"
}
```

### CORS

The dashboard page calls the API from its own origin, so it needs no CORS setup. Other web apps calling the API must be listed in `CORS_ORIGINS` (comma-separated). Wildcard origins are deliberately not used, because browsers reject `*` on credentialed requests.

---

## 🛠️ Troubleshooting

### ❗ Common Issues & Fixes

| Issue | Solution |
|------|------|
| **Connection to Fronius inverter fails** | Check network connectivity and inverter IP address. Ensure port 80/443 is open. |
| **InfluxDB write errors** | Verify InfluxDB URL, token, and bucket configuration. Test with `influx` CLI. |
| **No data in InfluxDB** | Ensure the collector service is running: `docker logs fronius-collector-beta`. Verify INFLUX_TOKEN is valid. |
| **Dashboard not accessible** | Verify dashboard service is running: `docker logs fronius-dashboard`. Check port 8080 is not in use. |
| **Dashboard shows "Failed to load status information"** | Check that InfluxDB is accessible from the dashboard container. Verify INFLUX_URL in .env. |
| **Charts show no data** | Wait 1-2 minutes for initial data collection, then refresh the dashboard. |
| **Grid Economics / Grid Balance are empty** | These read the aggregator's rollups. Make sure the aggregator is running: it's only started with `docker-compose.influx.yaml` (see Step 3). It backfills from raw data on startup, then runs daily at `AGGREGATION_SCHEDULE_HOUR:AGGREGATION_SCHEDULE_MINUTE`. Check `docker logs fronius-aggregator`, or force a backfill with `--backfill-only` (see Data Structure). |
| **Only collector and dashboard are running** | `docker compose up -d` alone doesn't start InfluxDB or the aggregator. Use `sh scripts/deploy-stack.sh` or pass both Compose files (see Step 3). |
| **Another web app gets CORS errors calling the API** | Add its origin to `CORS_ORIGINS` in `.env` and recreate the dashboard container. |
| **Memory usage shows "--"** | This can occur on some systems. The dashboard will still function normally. |
| **Weather widget shows nothing or is wrong** | Verify `WEATHER_LOCATION` is set in `.env` to a location string accepted by `wttr.in`. The dashboard container needs outbound HTTPS to `wttr.in`. |
| **Colorized output not working** | Ensure terminal supports ANSI escape codes. |
| **Docker compose fails to start** | Ensure `.env` file exists in project root with valid values. Run `docker compose logs` for details. Note: this project uses Docker Compose v2 (`docker compose` with a space); the legacy `docker-compose` v1 binary is not supported. |

---

## 🧪 Development & Tests

The test suite uses `pytest` and covers basic smoke tests, token redaction in the collector's config dump, collector log rotation, and the dashboard's CORS settings.

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt -r dashboard/requirements.txt -r requirements-dev.txt
.venv/bin/pytest -q
```

To work on the UI alone, see [dashboard/README.md](dashboard/README.md).

---

## 🚢 Continuous Deployment

`.forgejo/workflows/deploy.yml` is the active pipeline. It runs on a self-hosted Forgejo runner on the deployment host, triggered by a push to `main` or `dashboard` or by a manual dispatch:

1. **test** runs `pytest` in a `python:3.13-slim` container.
2. **deploy** resets the live working copy on the host to the pushed branch, runs `scripts/deploy-stack.sh` (rebuild and force-recreate), and waits up to 90 s for every container to report healthy. The job mounts the working copy at its real host path, so relative bind mounts such as `./logs` land in the working copy. The deployed branch and commit are passed to the dashboard and shown in System Status.

The host's `.env` stays in that working copy and is never committed.

`.gitlab-ci.yml` (the earlier GitLab pipeline) and `.github/workflows/docker-image.yml` (an early GitHub Actions experiment) are legacy and not used for deployment.

---

## 📄 License

This project is licensed under the MIT License. See [LICENSE](LICENSE) for more details.

---

## 📌 Contributing

Contributions are welcome! Please submit a pull request or open an issue for suggestions or bug reports.

---

## 🔗 Links

- [GitHub Repository](https://github.com/xknex/fronius-collector)
- [InfluxDB Documentation](https://docs.influxdata.com/)
- [Fronius Inverter API Docs](https://www.fronius.com/en/products/solar-inverters)
