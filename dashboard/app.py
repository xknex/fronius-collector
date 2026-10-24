#!/usr/bin/env python3
"""
Fronius Dashboard Backend API
Lightweight FastAPI server to serve the dashboard and query InfluxDB data.
"""

from fastapi import FastAPI
from fastapi.responses import HTMLResponse
from fastapi.middleware.cors import CORSMiddleware
from influxdb_client import InfluxDBClient
from influxdb_client.client.flux_table import FluxTable
import os
from pathlib import Path
from datetime import datetime, timedelta, timezone
import logging
import time
import json
from urllib.request import urlopen, Request
from urllib.error import URLError

# Load environment variables from .env file (for local development)
# In Docker, environment variables should be passed via docker-compose env_file and environment
try:
    from dotenv import load_dotenv
    
    # Try multiple paths
    possible_paths = [
        Path(__file__).parent.parent / ".env",  # /app/.env in container, or parent in local dev
        Path(__file__).parent / ".env",         # /app/dashboard/.env
        Path.cwd() / ".env",                    # Current working directory
    ]
    
    loaded = False
    for env_path in possible_paths:
        if env_path.exists():
            load_dotenv(env_path)
            print(f"✓ Loaded .env file from: {env_path}")
            loaded = True
            break
    
    if not loaded:
        print(f"ℹ No .env file found. Using environment variables from docker-compose or system.")
        print(f"  Checked paths: {[str(p) for p in possible_paths]}")
        
except ImportError:
    print("ℹ python-dotenv not installed, using environment variables passed by docker-compose or system")

# Try to use zoneinfo (Python 3.9+), fall back to pytz
try:
    from zoneinfo import ZoneInfo
    HAS_ZONEINFO = True
except ImportError:
    try:
        import pytz
        HAS_ZONEINFO = False
    except ImportError:
        HAS_ZONEINFO = None

try:
    import psutil
    HAS_PSUTIL = True
except ImportError:
    HAS_PSUTIL = False

# Setup logging
logging.basicConfig(level=logging.DEBUG, format='%(asctime)s - %(name)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

# Get timezone from environment or use system default
TIMEZONE = os.getenv("TZ", "UTC")

logger.info(f"Checking TZ environment variable...")
logger.info(f"TZ from os.getenv(): {TIMEZONE}")
logger.info(f"Full environment TZ: {os.environ.get('TZ', 'NOT SET')}")

# Set timezone for the application
if TIMEZONE != "UTC":
    os.environ['TZ'] = TIMEZONE
    try:
        import time as time_module
        time_module.tzset()
        logger.info(f"Successfully set TZ={TIMEZONE} and called tzset()")
    except AttributeError:
        logger.info(f"tzset() not available on this platform, TZ set to {TIMEZONE}")
else:
    logger.warning(f"No TZ environment variable found, defaulting to UTC")

logger.info(f"Application timezone: {TIMEZONE}")

# Create timezone object once at startup for better performance
try:
    if HAS_ZONEINFO:
        LOCAL_TZ = ZoneInfo(TIMEZONE)
        logger.info(f"Using ZoneInfo for timezone: {TIMEZONE}")
    elif HAS_ZONEINFO is False:
        LOCAL_TZ = pytz.timezone(TIMEZONE)
        logger.info(f"Using pytz for timezone: {TIMEZONE}")
    else:
        LOCAL_TZ = None
        logger.warning(f"No timezone library available, cannot set timezone to {TIMEZONE}")
except Exception as e:
    logger.error(f"Failed to initialize timezone {TIMEZONE}: {e}")
    LOCAL_TZ = None

# Helper function to convert UTC timestamps to local timezone
def to_local_time(dt):
    """Convert UTC datetime to local timezone using the TZ environment variable."""
    if dt is None:
        return dt
    
    # If datetime is naive, assume it's UTC
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    
    # Use pre-initialized timezone object
    if LOCAL_TZ:
        try:
            result = dt.astimezone(LOCAL_TZ)
            logger.debug(f"Converted {dt} -> {result}")
            return result
        except Exception as e:
            logger.error(f"Failed to convert timezone using {TIMEZONE}: {e}")
    
    # Fall back to system default
    logger.debug(f"Using system default timezone for {dt}")
    return dt.astimezone()

# Track app startup time for uptime calculation
APP_START_TIME = time.time()

# Preserve built-in range() for use inside endpoints where the parameter name shadows it
builtins_range = range

app = FastAPI(title="Fronius Dashboard")

# Add CORS middleware.
# allow_origins=["*"] together with allow_credentials=True is invalid per the
# CORS spec: browsers reject a wildcard origin on a credentialed request, and
# Starlette would send both headers at once. List explicit origins instead.
# The dashboard serves its own frontend from the same origin, so CORS only
# matters for other apps that call the API; configure them via CORS_ORIGINS.
CORS_ORIGINS = [
    origin.strip()
    for origin in os.getenv(
        "CORS_ORIGINS",
        "http://192.168.178.65:8080,http://dockerb0x.lan:8080",
    ).split(",")
    if origin.strip()
]

app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Initialize InfluxDB client
INFLUX_URL = os.getenv("INFLUX_URL", "http://localhost:8086")
INFLUX_TOKEN = os.getenv("INFLUX_TOKEN", "")
INFLUX_ORG = os.getenv("INFLUX_ORG", "org")
INFLUX_BUCKET = os.getenv("INFLUX_BUCKET", "fronius")

# Build / Git metadata (best-effort)
BUILD_TIME = os.getenv("BUILD_TIME")
try:
    if not BUILD_TIME:
        ts_path = Path("/app/.build_time")
        if ts_path.exists():
            BUILD_TIME = ts_path.read_text().strip()
except Exception:
    BUILD_TIME = None

GIT_REPO = os.getenv("GIT_REPO", "xknex/fronius-collector")
GIT_BRANCH = os.getenv("GIT_BRANCH", "dashboard")
GIT_COMMIT = os.getenv("GIT_COMMIT", "")
AUTO_FETCH_COMMIT = os.getenv("GIT_AUTO_FETCH_COMMIT", "true").lower() in ("1","true","yes","on")

def get_latest_commit(repo: str, branch: str, timeout: float = 3.0) -> str:
    try:
        url = f"https://api.github.com/repos/{repo}/commits/{branch}"
        req = Request(url, headers={"User-Agent": "fronius-dashboard"})
        with urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            sha = data.get("sha")
            if isinstance(sha, str) and len(sha) >= 7:
                return sha
    except URLError as e:
        logger.info(f"GitHub commit fetch failed (network): {e}")
    except Exception as e:
        logger.info(f"GitHub commit fetch error: {e}")
    return ""

if not GIT_COMMIT and AUTO_FETCH_COMMIT:
    GIT_COMMIT = get_latest_commit(GIT_REPO, GIT_BRANCH)

def local_build_time() -> str | None:
    if not BUILD_TIME:
        return None
    try:
        s = BUILD_TIME.strip()
        # Normalize 'Z' to +00:00 for fromisoformat
        if s.endswith('Z'):
            s = s[:-1] + '+00:00'
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return to_local_time(dt).strftime('%Y-%m-%d %H:%M:%S %Z')
    except Exception:
        return BUILD_TIME

try:
    influx_client = InfluxDBClient(url=INFLUX_URL, token=INFLUX_TOKEN, org=INFLUX_ORG)
    query_api = influx_client.query_api()
    logger.info(f"InfluxDB client initialized: {INFLUX_URL}")
except Exception as e:
    logger.error(f"Failed to initialize InfluxDB client: {e}")
    influx_client = None
    query_api = None

# Dashboard directory
DASHBOARD_DIR = Path(__file__).parent

@app.get("/", response_class=HTMLResponse)
async def root():
    """Serve the main dashboard."""
    with open(DASHBOARD_DIR / "index.html", "r") as f:
        return f.read()

@app.get("/favicon.svg")
async def favicon():
    """Serve the favicon."""
    from fastapi.responses import FileResponse
    return FileResponse(DASHBOARD_DIR / "favicon.svg", media_type="image/svg+xml")

@app.get("/logo.png")
async def logo():
    """Serve the logo image."""
    from fastapi.responses import FileResponse
    logo_path = DASHBOARD_DIR.parent / "frocol.png"
    return FileResponse(logo_path, media_type="image/png")

@app.get("/api/weather")
async def get_weather():
    """Get current weather from wttr.in for the configured location."""
    import subprocess
    location = os.getenv("WEATHER_LOCATION", "Berlin")
    try:
        result = subprocess.run(
            ["curl", "-s", f"wttr.in/{location}?format=3"],
            capture_output=True, text=True, timeout=5
        )
        if result.returncode == 0 and result.stdout.strip():
            return {"weather": result.stdout.strip(), "location": location}
        return {"weather": None, "location": location}
    except Exception as e:
        logger.warning(f"Weather fetch failed: {e}")
        return {"weather": None, "location": location}


@app.get("/api/weather/full")
async def get_weather_full():
    """Get full weather report + 3-day forecast from wttr.in for the configured location.

    Returns the plain-text wttr.in output (ASCII art + forecast panels) suitable
    for rendering in a monospace <pre> block in the dashboard modal.
    """
    import subprocess
    import re as _re
    location = os.getenv("WEATHER_LOCATION", "Berlin")
    try:
        result = subprocess.run(
            ["curl", "-s", f"wttr.in/{location}"],
            capture_output=True, text=True, timeout=10
        )
        raw = (result.stdout or "").strip()
        if result.returncode != 0 or not raw:
            return {"report": None, "location": location, "error": "wttr.in returned no data"}
        # Strip ANSI color escapes so the dark modal shows clean monospace text.
        clean = _re.sub(r"\x1b\[[0-9;]*m", "", raw)
        return {"report": clean, "location": location}
    except Exception as e:
        logger.warning(f"Full weather fetch failed: {e}")
        return {"report": None, "location": location, "error": str(e)}


@app.get("/api/battery/projection")
async def get_battery_projection():
    """Estimate when the battery will discharge down to 5% SOC.

    Uses current battery_soc and the recent (5 min) mean discharge rate from
    InfluxDB. Returns:
      - current_soc (%): latest Battery_SOC value
      - discharge_kw (kW): recent mean Battery_Discharging value (0 if not discharging)
      - hours_remaining (h | null): hours until SOC reaches 5% at current rate,
        null if battery is charging or the projection is unstable
      - projected_at (ISO timestamp | null): local-time ETA when SOC hits 5%
      - capacity_kwh (float, optional): battery capacity estimate if available

    Only counts discharge if the recent mean > 0.05 kW (treats idle noise as 0).
    """
    if query_api is None:
        return {"error": "InfluxDB not connected"}

    # Battery capacity (kWh) — env override, otherwise a reasonable default for
    # a GEN24 with one BYD HVS 5.1 module. The user can tune via env var.
    try:
        capacity_kwh = float(os.getenv("BATTERY_CAPACITY_KWH", "5.12"))
    except ValueError:
        capacity_kwh = 5.12

    threshold_pct = 5.0  # SOC floor we project down to

    try:
        # Latest SOC + recent mean discharge rate (5 min window).
        # We use mean() over the window so a single noisy spike doesn't dominate.
        query = f'''from(bucket: "{INFLUX_BUCKET}")
  |> range(start: -5m)
  |> filter(fn: (r) => r["_measurement"] == "fronius_clean")
  |> filter(fn: (r) => r["_field"] == "Battery_SOC" or r["_field"] == "Battery_Discharging" or r["_field"] == "Battery_Charging")
  |> last()'''

        result = query_api.query(query)

        current_soc = None
        discharge_kw = 0.0
        charging_kw = 0.0
        for table in result:
            for record in table.records:
                field = record.values.get("_field")
                value = record.get_value()
                if value is None:
                    continue
                if field == "Battery_SOC":
                    current_soc = float(value)
                elif field == "Battery_Discharging":
                    discharge_kw = float(value)
                elif field == "Battery_Charging":
                    charging_kw = float(value)

        if current_soc is None:
            return {"error": "Battery_SOC data unavailable", "current_soc": None}

        # Treat tiny noise as 0 — these fields jitter when battery is idle.
        EPS_KW = 0.05
        if discharge_kw < EPS_KW:
            discharge_kw = 0.0

        is_charging = charging_kw > EPS_KW
        is_discharging = discharge_kw > 0.0

        # If already at/below threshold, projection is "now or past".
        hours_remaining = None
        projected_at = None
        status = "ok"
        message = None

        if is_charging:
            status = "charging"
            message = "Battery is currently charging — no depletion projected."
        elif not is_discharging:
            status = "idle"
            message = "Battery is idle — no discharge to project."
        else:
            # Energy remaining above 5% floor (kWh)
            soc_above_floor = max(0.0, current_soc - threshold_pct)
            energy_remaining_kwh = (soc_above_floor / 100.0) * capacity_kwh
            hours_remaining = round(energy_remaining_kwh / discharge_kw, 2)
            eta_utc = datetime.now(timezone.utc) + timedelta(hours=hours_remaining)
            projected_at = to_local_time(eta_utc).isoformat()

        return {
            "current_soc": round(current_soc, 1),
            "threshold_pct": threshold_pct,
            "capacity_kwh": capacity_kwh,
            "discharge_kw": round(discharge_kw, 3),
            "charging_kw": round(charging_kw, 3),
            "is_discharging": is_discharging,
            "is_charging": is_charging,
            "hours_remaining": hours_remaining,
            "projected_at": projected_at,
            "status": status,
            "message": message,
        }
    except Exception as e:
        logger.error(f"Battery projection query failed: {e}", exc_info=True)
        return {"error": str(e)}

@app.get("/api/inverter/health")
async def get_inverter_health():
    """Get system status data directly from Fronius API.

    Queries CommonInverterData for AC voltage/frequency/power,
    GetInverterInfo for device status, and GetStorageRealtimeData for battery temperature.
    """
    inverter_host = os.getenv("FRONIUS_INVERTER_HOST", "")
    use_https = os.getenv("FRONIUS_INVERTER_USE_HTTPS", "false").lower() in ("1", "true", "yes")
    device_id = os.getenv("FRONIUS_INVERTER_DEVICE_ID", "1")
    verify_ssl = os.getenv("FRONIUS_INVERTER_VERIFY_SSL", "false").lower() in ("1", "true", "yes")

    if not inverter_host:
        return {"error": "FRONIUS_INVERTER_HOST not configured"}

    proto = "https" if use_https else "http"
    base = f"{proto}://{inverter_host}"

    data = {
        "ac_voltage": None,
        "ac_frequency": None,
        "ac_power": None,
        "day_energy": None,
        "device_status": None,
        "error_code": None,
        "battery_temp": None,
    }

    try:
        import requests as req

        # CommonInverterData — AC power, voltage, frequency
        url = f"{base}/solar_api/v1/GetInverterRealtimeData.cgi?Scope=Device&DeviceId={device_id}&DataCollection=CommonInverterData"
        r = req.get(url, timeout=5, verify=verify_ssl)
        r.raise_for_status()
        body = r.json().get("Body", {}).get("Data", {})

        def get_val(d, key):
            v = d.get(key)
            if isinstance(v, dict):
                return v.get("Value")
            return v

        data["ac_voltage"] = get_val(body, "UAC")
        data["ac_frequency"] = get_val(body, "FAC")
        data["ac_power"] = get_val(body, "PAC")
        data["day_energy"] = get_val(body, "DAY_ENERGY")

        # DAY_ENERGY is null on GEN24 — use today's spread from InfluxDB instead
        # (handled by the frontend from /api/data/today)

        # DeviceStatus from CommonInverterData response
        dev_status = body.get("DeviceStatus", {})
        if dev_status:
            data["device_status"] = dev_status.get("StatusCode")
            data["error_code"] = dev_status.get("ErrorCode", 0)

        # GetStorageRealtimeData — battery temperature
        try:
            url_storage = f"{base}/solar_api/v1/GetStorageRealtimeData.cgi?Scope=System"
            r3 = req.get(url_storage, timeout=5, verify=verify_ssl)
            r3.raise_for_status()
            storage_body = r3.json().get("Body", {}).get("Data", {})
            # Iterate storage devices to find Temperature_Cell
            for dev_key, dev_data in storage_body.items():
                controller = dev_data.get("Controller", {})
                if "Temperature_Cell" in controller:
                    data["battery_temp"] = controller["Temperature_Cell"]
                    break
        except Exception:
            pass

        return data
    except Exception as e:
        logger.warning(f"Inverter health query failed: {e}")
        return {"error": str(e)}

@app.get("/api/health")
async def health_check():
    """Detailed health check endpoint with latency and system info."""
    result = {
        "status": "ok",
        "service": "fronius-dashboard",
        "influxdb": "disconnected",
        "db_latency": None,
        "api_latency": None,
        "memory_usage": None,
        "timezone": TIMEZONE,
        "build_time": local_build_time(),
        "git_commit": GIT_COMMIT[:7] if GIT_COMMIT else None,
        "git_branch": GIT_BRANCH,
        "git_commit_full": GIT_COMMIT if GIT_COMMIT else None,
        "git_repo": GIT_REPO,
        "timestamp": datetime.now().isoformat()
    }
    
    # Check InfluxDB connection and measure latency
    if influx_client is not None:
        try:
            start = time.time()
            influx_client.health()
            latency = int((time.time() - start) * 1000)  # Convert to ms
            result["influxdb"] = "connected"
            result["db_latency"] = latency
        except Exception as e:
            result["influxdb"] = "error"
            result["status"] = "warning"
            logger.error(f"InfluxDB health check failed: {e}")
    else:
        result["status"] = "warning"
    
    # Measure API response time
    result["api_latency"] = 1  # Approximate, measured client-side is more accurate
    
    # Calculate uptime
    uptime_seconds = int(time.time() - APP_START_TIME)
    result["uptime"] = uptime_seconds
    
    # Get memory usage
    if HAS_PSUTIL:
        try:
            process = psutil.Process()
            memory_mb = process.memory_info().rss / 1024 / 1024
            result["memory_usage"] = int(memory_mb)
        except Exception as e:
            logger.warning(f"Failed to get memory usage: {e}")
            result["memory_usage"] = None
    
    return result

@app.get("/api/config/timezone")
async def get_timezone_config():
    """Get server timezone configuration."""
    return {
        "timezone": TIMEZONE,
        "server_time": to_local_time(datetime.now(timezone.utc)).isoformat()
    }

@app.get("/api/config/economics")
async def get_economics_config():
    """Get economics configuration (prices and currency) for frontend display."""
    return {
        "import_price": float(os.getenv("GRID_PRICE_PER_KWH", "0.27")),
        "export_price": float(os.getenv("FEEDIN_PRICE_PER_KWH", "0.0604")),
        "currency": os.getenv("CURRENCY", "EUR"),
        "currency_symbol": {"EUR": "€", "USD": "$", "GBP": "£", "CHF": "CHF"}.get(
            os.getenv("CURRENCY", "EUR"), os.getenv("CURRENCY", "EUR")
        )
    }

@app.get("/api/debug/timezone")
async def debug_timezone():
    """Debug endpoint to show timezone conversion."""
    now_utc = datetime.now(timezone.utc)
    now_local = to_local_time(now_utc)
    
    return {
        "environment_tz": TIMEZONE,
        "utc_now": now_utc.isoformat(),
        "utc_now_str": now_utc.strftime("%H:%M:%S"),
        "local_now": now_local.isoformat(),
        "local_now_str": now_local.strftime("%H:%M:%S"),
        "timezone_info": {
            "tzinfo": str(now_local.tzinfo),
            "utc_offset": str(now_local.utcoffset()),
            "dst": str(now_local.dst())
        }
    }

@app.get("/api/data/current")
async def get_current_data():
    """Get current energy data from InfluxDB (latest values)."""
    if query_api is None:
        return {"error": "InfluxDB not connected"}

    try:
        # Query latest values for key fields
        query = f'''from(bucket: "{INFLUX_BUCKET}")
  |> range(start: -1h)
  |> filter(fn: (r) => r["_measurement"] == "fronius_clean")
  |> filter(fn: (r) => r["_field"] == "Solar_Produced_Current" or r["_field"] == "Consumption_Current" or r["_field"] == "Grid_FeedIn_Current" or r["_field"] == "Battery_SOC" or r["_field"] == "Autonomy_Percentage" or r["_field"] == "Grid_Consumption_Current" or r["_field"] == "Battery_Charging" or r["_field"] == "Battery_Discharging")
  |> last()
'''

        result = query_api.query(query)

        # Parse results into dictionary
        data = {}
        for table in result:
            for record in table.records:
                field = record.values.get("_field")
                value = record.get_value()
                if field == "Solar_Produced_Current":
                    data["solar_production"] = value
                elif field == "Consumption_Current":
                    data["consumption"] = value
                elif field == "Grid_FeedIn_Current":
                    data["grid_feed_in"] = value
                elif field == "Battery_SOC":
                    data["battery_soc"] = value
                elif field == "Autonomy_Percentage":
                    data["autonomy"] = value
                elif field == "Grid_Consumption_Current":
                    data["grid_consumption"] = value
                elif field == "Battery_Charging":
                    data["battery_charging"] = value
                elif field == "Battery_Discharging":
                    data["battery_discharging"] = value

        # Calculate efficiency (solar production / consumption if available)
        if "solar_production" in data and "consumption" in data and data["consumption"] > 0:
            denom = data["solar_production"] + data.get("grid_consumption", 0)
            efficiency = (data["solar_production"] / denom) * 100 if denom > 0 else 0
            data["efficiency"] = round(min(efficiency, 100), 1)
        else:
            data["efficiency"] = 0

        return data
    except Exception as e:
        logger.error(f"Error querying current data: {e}")
        return {"error": str(e)}

@app.get("/api/data/power")
async def get_power_data(range: str = "24h"):
    """Get power flow data with configurable time range.
    
    Supported ranges: 3h, 12h, 24h, 7d
    Automatically adjusts aggregation window for optimal visualization.
    """
    if query_api is None:
        return {"error": "InfluxDB not connected"}
    
    # Define range parameters: (query_range, agg_window, points_expected)
    range_config = {
        "3h": ("-3h", "5m", 36),
        "12h": ("-12h", "15m", 48),
        "24h": ("-24h", "30m", 48),
        "7d": ("-7d", "4h", 42)
    }
    
    if range not in range_config:
        return {"error": f"Invalid range. Supported: {', '.join(range_config.keys())}"}
    
    query_range, agg_window, expected_points = range_config[range]
    
    try:
        # Query power data with appropriate aggregation (including battery SOC)
        query = f'''from(bucket: "{INFLUX_BUCKET}")
  |> range(start: {query_range})
  |> filter(fn: (r) => r["_measurement"] == "fronius_clean")
  |> filter(fn: (r) => r["_field"] == "Solar_Produced_Current" or r["_field"] == "Consumption_Current" or r["_field"] == "Battery_SOC")
  |> aggregateWindow(every: {agg_window}, fn: mean, createEmpty: false)
  |> sort(columns: ["_time"])
'''
        
        result = query_api.query(query)
        
        # Parse results into time series
        solar_data = {}
        consumption_data = {}
        battery_data = {}
        timestamps = []
        
        for table in result:
            for record in table.records:
                field = record.values.get("_field")
                timestamp = record.values.get("_time")
                value = record.get_value()
                
                # Convert to local time
                local_timestamp = to_local_time(timestamp)
                
                # Format time based on range
                if range == "3h":
                    time_key = local_timestamp.strftime("%H:%M")
                elif range == "12h":
                    time_key = local_timestamp.strftime("%H:%M")
                elif range == "24h":
                    time_key = local_timestamp.strftime("%H:%M")
                else:  # 7d
                    time_key = local_timestamp.strftime("%a %H:%M")
                
                if field == "Solar_Produced_Current":
                    solar_data[timestamp] = value
                elif field == "Consumption_Current":
                    consumption_data[timestamp] = value
                elif field == "Battery_SOC":
                    battery_data[timestamp] = value
                
                if timestamp not in timestamps:
                    timestamps.append(timestamp)
        
        # Sort timestamps
        timestamps.sort()
        
        # Generate labels based on timestamps
        labels = []
        if range == "3h":
            labels = [to_local_time(t).strftime("%H:%M") for t in timestamps]
        elif range == "12h":
            labels = [to_local_time(t).strftime("%H:%M") for t in timestamps]
        elif range == "24h":
            labels = [to_local_time(t).strftime("%H:%M") for t in timestamps]
        else:  # 7d
            labels = [to_local_time(t).strftime("%a %H:%M") for t in timestamps]
        
        # Build data arrays
        solar = [solar_data.get(t, 0) for t in timestamps]
        consumption = [consumption_data.get(t, 0) for t in timestamps]
        battery = [battery_data.get(t, 0) for t in timestamps]
        
        # Log for debugging
        if labels:
            logger.info(f"Power data for range={range}: first_label={labels[0]}, last_label={labels[-1]}, points={len(labels)}")
            if timestamps:
                logger.debug(f"First timestamp UTC: {timestamps[0]}, Local: {to_local_time(timestamps[0])}")
                logger.debug(f"Last timestamp UTC: {timestamps[-1]}, Local: {to_local_time(timestamps[-1])}")
        
        return {
            "labels": labels,
            "solar": solar,
            "consumption": consumption,
            "battery": battery,
            "range": range,
            "points": len(timestamps)
        }
    except Exception as e:
        logger.error(f"Error querying power data for range {range}: {e}", exc_info=True)
        return {"error": str(e)}

@app.get("/api/data/24h")
async def get_24h_data():
    """Get 24-hour historical data for power flow chart. (Legacy endpoint - use /api/data/power?range=24h)"""
    return await get_power_data(range="24h")

def get_today_partial() -> dict:
    """Compute today's partial kWh values from raw data using spread().

    Queries fronius_clean for the spread (max - min) of Grid_Consumption_Total
    and Grid_FeedIn_Total since local midnight. This gives today's actual delta.

    Returns:
        dict with keys grid_import_kwh (float) and grid_export_kwh (float).
        Returns zeros if no data is available.
    """
    default = {"grid_import_kwh": 0.0, "grid_export_kwh": 0.0}

    if query_api is None:
        return default

    try:
        # Calculate today's start: local midnight converted to UTC
        now_local = to_local_time(datetime.now(timezone.utc))
        if LOCAL_TZ:
            local_midnight = now_local.replace(hour=0, minute=0, second=0, microsecond=0)
        else:
            local_midnight = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)

        today_start_utc = local_midnight.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

        query = f'''from(bucket: "{INFLUX_BUCKET}")
  |> range(start: {today_start_utc})
  |> filter(fn: (r) => r["_measurement"] == "fronius_clean")
  |> filter(fn: (r) => r["_field"] == "Grid_Consumption_Total" or r["_field"] == "Grid_FeedIn_Total")
  |> spread()'''

        result = query_api.query(query)

        values = {}
        for table in result:
            for record in table.records:
                field = record.values.get("_field")
                value = record.get_value()
                if field and value is not None:
                    values[field] = max(0.0, float(value))

        return {
            "grid_import_kwh": values.get("Grid_Consumption_Total", 0.0),
            "grid_export_kwh": values.get("Grid_FeedIn_Total", 0.0),
        }
    except Exception as e:
        logger.error(f"Error computing today's partial data: {e}", exc_info=True)
        return default


@app.get("/api/data/economics")
async def get_economics_data(range: str = "7d"):
    """Return import costs and export income bars with stable labels.

    Ranges:
    - 7d: last 7 days (rightmost = today)
    - 1month: last 30 days (rightmost = today)
    - 1year: last 12 months (rightmost = current month)

    Queries pre-aggregated measurements (fronius_agg_daily / fronius_agg_monthly)
    for fast response times instead of scanning millions of raw data points.
    """
    time_range = range
    
    if query_api is None:
        return {"error": "InfluxDB not connected"}

    # Configurable measurement prefix (default: "fronius_agg")
    AGG_PREFIX = os.getenv("AGGREGATION_MEASUREMENT_PREFIX", "fronius_agg")

    cfg = {
        "7d":     {"range_days": 8,   "points": 7,  "label": "%a",     "bucket": "day"},
        "1month": {"range_days": 31,  "points": 30, "label": "%d.%m.", "bucket": "day"},
        "1year":  {"range_days": 366, "points": 12, "label": "%b %Y",  "bucket": "month"},
    }
    if time_range not in cfg:
        return {"error": f"Invalid range. Supported: {', '.join(cfg.keys())}"}

    range_days = cfg[time_range]["range_days"]
    bucket_type = cfg[time_range]["bucket"]
    points_expected = cfg[time_range]["points"]
    label_fmt = cfg[time_range]["label"]

    try:
        # Determine which aggregated measurement to query
        if bucket_type == "day":
            measurement = f"{AGG_PREFIX}_daily"
        else:
            measurement = f"{AGG_PREFIX}_monthly"

        # Query pre-aggregated data
        query = f'''from(bucket: "{INFLUX_BUCKET}")
  |> range(start: -{range_days}d)
  |> filter(fn: (r) => r["_measurement"] == "{measurement}")
  |> filter(fn: (r) => r["_field"] == "grid_import_kwh" or r["_field"] == "grid_export_kwh")
  |> sort(columns: ["_time"])'''

        agg_result = query_api.query(query)

        # Parse aggregated results into dict keyed by timestamp
        # Each record has _time, _field, _value
        import_by_key = {}
        export_by_key = {}

        for table in agg_result:
            for rec in table.records:
                val = rec.get_value()
                if val is None:
                    continue
                ts = rec.get_time()
                local_ts = to_local_time(ts)
                field = rec.values.get("_field")

                if bucket_type == "day":
                    key = local_ts.strftime("%Y-%m-%d")
                else:
                    key = local_ts.strftime("%Y-%m")

                if field == "grid_import_kwh":
                    import_by_key[key] = float(val)
                elif field == "grid_export_kwh":
                    export_by_key[key] = float(val)

        # Fallback strategy: if aggregated measurements are empty (e.g. before
        # backfill completes), we return zeros — NOT the slow raw query.
        # The .get(k, 0.0) pattern below handles this gracefully.
        logger.info(f"Economics agg query range={time_range}: measurement={measurement}, "
                    f"import keys={len(import_by_key)}, export keys={len(export_by_key)}")

        now_local = to_local_time(datetime.now(timezone.utc))

        # Add today's partial data for the current bucket
        if bucket_type == "day":
            today_key = now_local.date().strftime("%Y-%m-%d")
            today_partial = get_today_partial()
            # Override or add today's values (today won't have aggregated data yet)
            import_by_key[today_key] = today_partial["grid_import_kwh"]
            export_by_key[today_key] = today_partial["grid_export_kwh"]
        else:
            # For 1year range, add today's partial to current month
            current_month_key = now_local.strftime("%Y-%m")
            today_partial = get_today_partial()
            # Add to existing monthly value (if month has aggregated data) or set it
            import_by_key[current_month_key] = import_by_key.get(current_month_key, 0.0) + today_partial["grid_import_kwh"]
            export_by_key[current_month_key] = export_by_key.get(current_month_key, 0.0) + today_partial["grid_export_kwh"]

        # Build expected bucket keys and labels (local time based)
        if bucket_type == "day":
            ts_keys = [(now_local.date() - timedelta(days=i)).strftime("%Y-%m-%d")
                       for i in reversed(builtins_range(points_expected))]
            labels = [datetime.strptime(k, "%Y-%m-%d").strftime(label_fmt) for k in ts_keys]
        else:  # month
            y = now_local.year; m = now_local.month
            ts_keys = []
            for _ in builtins_range(points_expected):
                ts_keys.append(f"{y:04d}-{m:02d}")
                m -= 1
                if m == 0:
                    m = 12; y -= 1
            ts_keys.reverse()
            labels = [datetime.strptime(k, "%Y-%m").strftime(label_fmt) for k in ts_keys]

        # Map aggregated values to expected keys (0.0 for missing days/months)
        imp_vals = [import_by_key.get(k, 0.0) for k in ts_keys]
        exp_vals = [export_by_key.get(k, 0.0) for k in ts_keys]

        # Monetary calculation
        import_price = float(os.getenv("GRID_PRICE_PER_KWH", "0.27"))
        export_price = float(os.getenv("FEEDIN_PRICE_PER_KWH", "0.0604"))
        currency_symbol = {"EUR": "€", "USD": "$", "GBP": "£", "CHF": "CHF"}.get(
            os.getenv("CURRENCY", "EUR"), os.getenv("CURRENCY", "EUR")
        )
        import_costs = [round(val * import_price, 2) for val in imp_vals]
        export_income = [round(val * export_price, 2) for val in exp_vals]

        logger.info(f"Economics result range={time_range}: labels={labels}, import_costs={import_costs}, export_income={export_income}")

        return {
            "labels": labels,
            "import_costs": import_costs,
            "export_income": export_income,
            "import_kwh": [round(v, 2) for v in imp_vals],
            "export_kwh": [round(v, 2) for v in exp_vals],
            "import_price": import_price,
            "export_price": export_price,
            "currency_symbol": currency_symbol,
            "range": time_range,
            "points": len(labels)
        }
    except Exception as e:
        logger.error(f"Error querying economics data for range {time_range}: {e}", exc_info=True)
        return {"error": str(e)}

@app.get("/api/data/7d")
async def get_7d_data():
    """Get 7-day historical data for grid economics. (Legacy endpoint - use /api/data/economics?range=7d)"""
    return await get_economics_data(range="7d")

@app.get("/api/data/today")
async def get_today_stats():
    """Get today's energy statistics (deltas for today only, not lifetime totals)."""
    if query_api is None:
        return {"error": "InfluxDB not connected"}
    
    try:
        # Calculate today's start: local midnight converted to UTC
        now_local = to_local_time(datetime.now(timezone.utc))
        if LOCAL_TZ:
            local_midnight = now_local.replace(hour=0, minute=0, second=0, microsecond=0)
        else:
            local_midnight = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)

        today_start_utc = local_midnight.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

        # Use spread() (max - min) for cumulative counters — gives today's delta
        query = f'''from(bucket: "{INFLUX_BUCKET}")
  |> range(start: {today_start_utc})
  |> filter(fn: (r) => r["_measurement"] == "fronius_clean")
  |> filter(fn: (r) => r["_field"] == "Solar_Produced_Total" or r["_field"] == "Consumption_Total" or r["_field"] == "Grid_FeedIn_Total" or r["_field"] == "Grid_Consumption_Total")
  |> spread()'''

        result = query_api.query(query)

        data = {
            "solar_production": 0.0,
            "consumption": 0.0,
            "grid_export": 0.0,
            "grid_import": 0.0,
        }

        for table in result:
            for record in table.records:
                field = record.values.get("_field")
                value = record.get_value()
                if value is None:
                    continue
                val = max(0.0, float(value))
                if field == "Solar_Produced_Total":
                    data["solar_production"] = round(val, 2)
                elif field == "Consumption_Total":
                    data["consumption"] = round(val, 2)
                elif field == "Grid_FeedIn_Total":
                    data["grid_export"] = round(val, 2)
                elif field == "Grid_Consumption_Total":
                    data["grid_import"] = round(val, 2)

        return data
    except Exception as e:
        logger.error(f"Error querying today stats: {e}")
        return {"error": str(e)}

@app.get("/api/data/monthly")
async def get_monthly_stats():
    """Get current month's energy statistics using spread() from raw data."""
    if query_api is None:
        return {"error": "InfluxDB not connected"}

    try:
        # Calculate start of current month in UTC
        now_local = to_local_time(datetime.now(timezone.utc))
        if LOCAL_TZ:
            month_start = now_local.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        else:
            month_start = datetime.now(timezone.utc).replace(day=1, hour=0, minute=0, second=0, microsecond=0)

        month_start_utc = month_start.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

        # Use spread() for cumulative counters this month
        query = f'''from(bucket: "{INFLUX_BUCKET}")
  |> range(start: {month_start_utc})
  |> filter(fn: (r) => r["_measurement"] == "fronius_clean")
  |> filter(fn: (r) => r["_field"] == "Solar_Produced_Total" or r["_field"] == "Grid_FeedIn_Total" or r["_field"] == "Grid_Consumption_Total")
  |> spread()'''

        result = query_api.query(query)

        values = {}
        for table in result:
            for record in table.records:
                field = record.values.get("_field")
                value = record.get_value()
                if field and value is not None:
                    values[field] = max(0.0, float(value))

        solar = values.get("Solar_Produced_Total", 0.0)
        grid_export = values.get("Grid_FeedIn_Total", 0.0)
        grid_import = values.get("Grid_Consumption_Total", 0.0)

        # Self-consumption: solar produced minus what was exported
        self_consumed = max(0.0, solar - grid_export)
        self_consumption_pct = round((self_consumed / solar) * 100, 1) if solar > 0 else 0.0

        # CO2 avoided: standard factor 0.4 kg CO2 per kWh solar produced
        co2_factor = float(os.getenv("CO2_FACTOR", "0.4"))
        co2_avoided = round(solar * co2_factor, 1)

        return {
            "solar_production": round(solar, 2),
            "grid_export": round(grid_export, 2),
            "grid_import": round(grid_import, 2),
            "self_consumption": self_consumption_pct,
            "co2_avoided": co2_avoided,
        }
    except Exception as e:
        logger.error(f"Error querying monthly stats: {e}")
        return {"error": str(e)}

@app.get("/api/data/balance")
async def get_grid_balance(range: str = "7d"):
    """Return per-day or per-month grid import and export kWh values.

    Ranges:
    - 7d: last 7 days (one bar per day)
    - 1month: last 30 days (one bar per day)
    - 1year: last 12 months (one bar per month)

    Same structure as /api/data/economics but returns raw kWh instead of monetary values.
    """
    time_range = range

    if query_api is None:
        return {"error": "InfluxDB not connected"}

    AGG_PREFIX = os.getenv("AGGREGATION_MEASUREMENT_PREFIX", "fronius_agg")

    cfg = {
        "7d":     {"range_days": 8,   "points": 7,  "label": "%a",     "bucket": "day"},
        "1month": {"range_days": 31,  "points": 30, "label": "%d.%m.", "bucket": "day"},
        "1year":  {"range_days": 366, "points": 12, "label": "%b %Y",  "bucket": "month"},
    }
    if time_range not in cfg:
        return {"error": f"Invalid range. Supported: {', '.join(cfg.keys())}"}

    range_days = cfg[time_range]["range_days"]
    bucket_type = cfg[time_range]["bucket"]
    points_expected = cfg[time_range]["points"]
    label_fmt = cfg[time_range]["label"]

    try:
        # Determine which aggregated measurement to query
        if bucket_type == "day":
            measurement = f"{AGG_PREFIX}_daily"
        else:
            measurement = f"{AGG_PREFIX}_monthly"

        # Query pre-aggregated data (energy + autonomy)
        query = f'''from(bucket: "{INFLUX_BUCKET}")
  |> range(start: -{range_days}d)
  |> filter(fn: (r) => r["_measurement"] == "{measurement}")
  |> filter(fn: (r) => r["_field"] == "grid_import_kwh" or r["_field"] == "grid_export_kwh" or r["_field"] == "avg_autonomy_pct")
  |> sort(columns: ["_time"])'''

        agg_result = query_api.query(query)

        import_by_key = {}
        export_by_key = {}
        autonomy_by_key = {}

        for table in agg_result:
            for rec in table.records:
                val = rec.get_value()
                if val is None:
                    continue
                ts = rec.get_time()
                local_ts = to_local_time(ts)
                field = rec.values.get("_field")

                if bucket_type == "day":
                    key = local_ts.strftime("%Y-%m-%d")
                else:
                    key = local_ts.strftime("%Y-%m")

                if field == "grid_import_kwh":
                    import_by_key[key] = float(val)
                elif field == "grid_export_kwh":
                    export_by_key[key] = float(val)
                elif field == "avg_autonomy_pct":
                    autonomy_by_key[key] = float(val)

        now_local = to_local_time(datetime.now(timezone.utc))

        # Add today's partial data
        if bucket_type == "day":
            today_key = now_local.date().strftime("%Y-%m-%d")
            today_partial = get_today_partial()
            import_by_key[today_key] = today_partial["grid_import_kwh"]
            export_by_key[today_key] = today_partial["grid_export_kwh"]
        else:
            current_month_key = now_local.strftime("%Y-%m")
            today_partial = get_today_partial()
            import_by_key[current_month_key] = import_by_key.get(current_month_key, 0.0) + today_partial["grid_import_kwh"]
            export_by_key[current_month_key] = export_by_key.get(current_month_key, 0.0) + today_partial["grid_export_kwh"]

        # Fallback: if no aggregated autonomy data, query raw Autonomy_Percentage
        # using aggregateWindow(mean) — this is lightweight (returns 1 value per window)
        if not autonomy_by_key:
            agg_window = "1d" if bucket_type == "day" else "30d"
            query_autonomy = f'''from(bucket: "{INFLUX_BUCKET}")
  |> range(start: -{range_days}d)
  |> filter(fn: (r) => r["_measurement"] == "fronius_clean")
  |> filter(fn: (r) => r["_field"] == "Autonomy_Percentage")
  |> aggregateWindow(every: {agg_window}, fn: mean, createEmpty: false)
  |> sort(columns: ["_time"])'''
            try:
                autonomy_result = query_api.query(query_autonomy)
                for table in autonomy_result:
                    for rec in table.records:
                        val = rec.get_value()
                        if val is None:
                            continue
                        local_ts = to_local_time(rec.get_time())
                        if bucket_type == "day":
                            key = local_ts.strftime("%Y-%m-%d")
                        else:
                            key = local_ts.strftime("%Y-%m")
                        # For day bucket: keep the value per local day (may get multiple
                        # UTC-day windows mapping to the same local day — average them)
                        if key in autonomy_by_key:
                            autonomy_by_key[key] = (autonomy_by_key[key] + float(val)) / 2
                        else:
                            autonomy_by_key[key] = float(val)
            except Exception as e:
                logger.warning(f"Autonomy fallback query failed: {e}")

        # Build expected bucket keys and labels
        if bucket_type == "day":
            ts_keys = [(now_local.date() - timedelta(days=i)).strftime("%Y-%m-%d")
                       for i in reversed(builtins_range(points_expected))]
            labels = [datetime.strptime(k, "%Y-%m-%d").strftime(label_fmt) for k in ts_keys]
        else:
            y = now_local.year; m = now_local.month
            ts_keys = []
            for _ in builtins_range(points_expected):
                ts_keys.append(f"{y:04d}-{m:02d}")
                m -= 1
                if m == 0:
                    m = 12; y -= 1
            ts_keys.reverse()
            labels = [datetime.strptime(k, "%Y-%m").strftime(label_fmt) for k in ts_keys]

        imp_vals = [import_by_key.get(k, 0.0) for k in ts_keys]
        exp_vals = [export_by_key.get(k, 0.0) for k in ts_keys]
        autonomy_vals = [autonomy_by_key.get(k, 0.0) for k in ts_keys]

        return {
            "labels": labels,
            "import_kwh": [round(v, 2) for v in imp_vals],
            "export_kwh": [round(v, 2) for v in exp_vals],
            "autonomy": [round(v, 1) for v in autonomy_vals],
            "range": time_range,
            "points": len(labels)
        }
    except Exception as e:
        logger.error(f"Error querying grid balance for range {time_range}: {e}", exc_info=True)
        return {"error": str(e)}

if __name__ == "__main__":
    import uvicorn
    port = int(os.getenv("DASHBOARD_PORT", "8080"))
    uvicorn.run(app, host="0.0.0.0", port=port)
