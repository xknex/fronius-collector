#!/usr/bin/env python3
"""
Fronius GEN24 Lean Collector (Env-driven config + Colorized + Logging + Totals + Unit Tags)

Fixes:
- Corrects Consumption_Total logic (was mirroring Grid_FeedIn_Total)
- Aligns totals with Fronius Smart Meter data semantics
"""

import argparse
import copy
import os
import re
import sys
import time
import requests
from typing import Dict, Any, Optional
from datetime import datetime, timezone
from influxdb_client import InfluxDBClient, Point, WritePrecision
from influxdb_client.client.write_api import SYNCHRONOUS
from dotenv import load_dotenv

load_dotenv()  # loads .env into os.environ (only fills missing env vars)

# -----------------------
# Globals / Verbose
# -----------------------
VERBOSE = False
USE_COLOR = True
CFG: Dict[str, Any] = {}
LOG_FILE = "/app/logs/collector.log"
# Size-based rotation for LOG_FILE (one line per poll grows ~1.7 MB/day at 10 s).
LOG_MAX_BYTES = int(os.environ.get("COLLECTOR_LOG_MAX_BYTES", 10 * 1024 * 1024))
LOG_BACKUP_COUNT = int(os.environ.get("COLLECTOR_LOG_BACKUP_COUNT", 5))

# -----------------------
# Constants
# -----------------------
REQUEST_TIMEOUT = 10
MAX_RETRIES = 3
BACKOFF_MULTIPLIER = 2.0

# -----------------------
# Banner
# -----------------------

def print_banner():
    banner = r"""
                                                                                               
@@@@@@@@  @@@@@@@    @@@@@@   @@@  @@@  @@@  @@@  @@@   @@@@@@                                 
@@@@@@@@  @@@@@@@@  @@@@@@@@  @@@@ @@@  @@@  @@@  @@@  @@@@@@@                                 
@@!       @@!  @@@  @@!  @@@  @@!@!@@@  @@!  @@!  @@@  !@@                                     
!@!       !@!  @!@  !@!  @!@  !@!!@!@!  !@!  !@!  @!@  !@!                                     
@!!!:!    @!@!!@!   @!@  !@!  @!@ !!@!  !!@  @!@  !@!  !!@@!!                                  
!!!!!:    !!@!@!    !@!  !!!  !@!  !!!  !!!  !@!  !!!   !!@!!!                                 
!!:       !!: :!!   !!:  !!!  !!:  !!!  !!:  !!:  !!!       !:!                                
:!:       :!:  !:!  :!:  !:!  :!:  !:!  :!:  :!:  !:!      !:!                                 
 ::       ::   :::  ::::: ::   ::   ::   ::  ::::: ::  :::: ::                                 
 :         :   : :   : :  :   ::    :   :     : :  :   :: : :                                  
       @@@@@@@   @@@@@@   @@@       @@@       @@@@@@@@   @@@@@@@  @@@@@@@   @@@@@@   @@@@@@@   
      @@@@@@@@  @@@@@@@@  @@@       @@@       @@@@@@@@  @@@@@@@@  @@@@@@@  @@@@@@@@  @@@@@@@@  
      !@@       @@!  @@@  @@!       @@!       @@!       !@@         @@!    @@!  @@@  @@!  @@@  
      !@!       !@!  @!@  !@!       !@!       !@!       !@!         !@!    !@!  @!@  !@!  @!@  
      !@!       @!@  !@!  @!!       @!!       @!!!:!    !@!         @!!    @!@  !@!  @!@!!@!   
      !!!       !@!  !!!  !!!       !!!       !!!!!:    !!!         !!!    !@!  !!!  !!@!@!    
      :!!       !!:  !!!  !!:       !!:       !!:       :!!         !!:    !!:  !!!  !!: :!!   
      :!:       :!:  !:!   :!:       :!:      :!:       :!:         :!:    :!:  !:!  :!:  !:!  
       ::: :::  ::::: ::   :: ::::   :: ::::   :: ::::   ::: :::     ::    ::::: ::  ::   :::  
       :: :: :   : :  :   : :: : :  : :: : :  : :: ::    :: :: :     :      : :  :    :   : :  

"""
    print(colorize(banner, "cyan") if USE_COLOR else banner)

# -----------------------
# Logging helpers
# -----------------------
def ts() -> str:
    return datetime.now().strftime("%Y-%m-%d/%H:%M:%S")

def _rotate_log(path: str, backup_count: int):
    """Shift path -> path.1 -> path.2 ..., dropping the oldest backup."""
    if backup_count <= 0:
        os.remove(path)
        return
    for i in range(backup_count - 1, 0, -1):
        src = f"{path}.{i}"
        if os.path.exists(src):
            os.replace(src, f"{path}.{i + 1}")
    os.replace(path, f"{path}.1")

def log_to_file(line: str, path: Optional[str] = None,
                max_bytes: Optional[int] = None, backup_count: Optional[int] = None):
    """Append plain text log line to collector.log, rotating it by size.

    The file is rotated before a write that would push it past max_bytes,
    keeping backup_count old files (collector.log.1 is the newest).
    max_bytes <= 0 disables rotation. Logging must never crash the collector,
    so all errors are swallowed.
    """
    path = path or LOG_FILE
    max_bytes = LOG_MAX_BYTES if max_bytes is None else max_bytes
    backup_count = LOG_BACKUP_COUNT if backup_count is None else backup_count
    data = line + "\n"
    try:
        if max_bytes > 0 and os.path.exists(path):
            size = os.path.getsize(path)
            if size > 0 and size + len(data.encode("utf-8")) > max_bytes:
                _rotate_log(path, backup_count)
        with open(path, "a") as f:
            f.write(data)
    except Exception:
        pass

def print_log(line: str, color: Optional[str] = None):
    """Unified print + logfile output"""
    line_plain = remove_ansi(line)
    log_to_file(line_plain)
    if color and USE_COLOR:
        print(colorize(line, color))
    else:
        print(line)

def colorize(text: str, color: str) -> str:
    if not USE_COLOR:
        return text
    colors = {
        "red": "\033[31m",
        "green": "\033[32m",
        "yellow": "\033[33m",
        "blue": "\033[34m",
        "magenta": "\033[35m",
        "cyan": "\033[36m",
        "gray": "\033[90m",
        "reset": "\033[0m",
    }
    return f"{colors.get(color,'')}{text}{colors['reset']}"

def remove_ansi(text: str) -> str:
    import re
    ansi_escape = re.compile(r"\x1B\[[0-?]*[ -/]*[@-~]")
    return ansi_escape.sub("", text)

def info(msg): print_log(f"{ts()} [INFO] {msg}", "cyan")
def warn(msg): print_log(f"{ts()} [WARN] {msg}", "yellow")
def err(msg):  print_log(f"{ts()} [ERROR] {msg}", "red")

def vprint(msg: str):
    if VERBOSE:
        print_log(f"{ts()} [VERBOSE] {msg}", "gray")

# -----------------------
# Helpers
# -----------------------
def safe_val(v, default: float = 0.0) -> float:
    try:
        if v is None:
            return default
        return float(v)
    except Exception:
        return default

def round2(v: Optional[float]) -> Optional[float]:
    if v is None:
        return None
    try:
        return round(float(v), 2)
    except Exception:
        return None

def round1(v: Optional[float]) -> Optional[float]:
    """Round to 1 decimal place (used for SOC)."""
    if v is None:
        return None
    try:
        return round(float(v), 1)
    except Exception:
        return None

def kW_from_W(w: Optional[float]) -> Optional[float]:
    if w is None:
        return None
    return round2(safe_val(w) / 1000.0)

def kWh_from_Wh(w: Optional[float]) -> Optional[float]:
    if w is None:
        return None
    return round2(safe_val(w) / 1000.0)

def now_utc() -> datetime:
    return datetime.now(timezone.utc)

# -----------------------
# Default Config
# -----------------------
DEFAULT_CONFIG = {
    "inverter": {
        "host": "fronius",
        "use_https": False,
        "verify_ssl": False,
        "device_id": 1,
    },
    "influxdb": {
        "url": "http://OUR_INFLUXDB_HOST:8086",
        "token": "YOUR_INFLUXDB_TOKEN",
        "org": "org",
        "bucket": "fronius",
    },
    "polling": {"interval": 10},
    "tags": {"source": "SymoGEN24", "site": "home"},
}

# -----------------------
# Environment config loader
# -----------------------
def env_bool(name: str, default: bool) -> bool:
    v = os.environ.get(name)
    if v is None:
        return default
    return str(v).strip().lower() in ("1", "true", "yes", "on")

def env_int(name: str, default: int) -> int:
    v = os.environ.get(name)
    if v is None:
        return default
    try:
        return int(v)
    except Exception:
        try:
            return int(float(v))
        except Exception:
            return default

def env_float(name: str, default: float) -> float:
    v = os.environ.get(name)
    if v is None:
        return default
    try:
        return float(v)
    except Exception:
        return default

def redact_config(cfg: Dict[str, Any]) -> Dict[str, Any]:
    """Return a copy of the config with secret values masked.

    Used for logging only. The live config keeps the real token so the
    collector can still authenticate to InfluxDB.
    """
    redacted = copy.deepcopy(cfg)
    token = redacted.get("influxdb", {}).get("token")
    if token:
        redacted["influxdb"]["token"] = f"***REDACTED(len={len(str(token))})***"
    return redacted


def load_config_from_env() -> Dict[str, Any]:
    cfg = copy.deepcopy(DEFAULT_CONFIG)

    cfg["inverter"]["host"] = os.environ.get("FRONIUS_INVERTER_HOST", cfg["inverter"]["host"])
    cfg["inverter"]["use_https"] = env_bool("FRONIUS_INVERTER_USE_HTTPS", cfg["inverter"]["use_https"])
    cfg["inverter"]["verify_ssl"] = env_bool("FRONIUS_INVERTER_VERIFY_SSL", cfg["inverter"]["verify_ssl"])
    cfg["inverter"]["device_id"] = env_int("FRONIUS_INVERTER_DEVICE_ID", cfg["inverter"]["device_id"])

    cfg["influxdb"]["url"] = os.environ.get("INFLUX_URL", cfg["influxdb"]["url"])
    cfg["influxdb"]["token"] = os.environ.get("INFLUX_TOKEN", cfg["influxdb"]["token"])
    cfg["influxdb"]["org"] = os.environ.get("INFLUX_ORG", cfg["influxdb"]["org"])
    cfg["influxdb"]["bucket"] = os.environ.get("INFLUX_BUCKET", cfg["influxdb"]["bucket"])

    cfg["polling"]["interval"] = env_float("POLLING_INTERVAL", cfg["polling"]["interval"])

    cfg["tags"]["source"] = os.environ.get("TAG_SOURCE", cfg["tags"]["source"])
    cfg["tags"]["site"] = os.environ.get("TAG_SITE", cfg["tags"]["site"])

    tags_override = os.environ.get("TAGS")
    if tags_override:
        for pair in tags_override.split(","):
            if "=" in pair:
                k, v = pair.split("=", 1)
                cfg["tags"][k.strip()] = v.strip()

    info("Config loaded from environment variables")
    vprint(f"Config: {redact_config(cfg)}")
    return cfg

def validate_config(cfg: Dict[str, Any]) -> None:
    """Validate critical configuration values."""
    # Validate InfluxDB config
    if not cfg["influxdb"]["token"] or cfg["influxdb"]["token"] == "YOUR_INFLUXDB_TOKEN":
        err("INFLUX_TOKEN is not set or still has default value")
        sys.exit(1)
    if not cfg["influxdb"]["url"]:
        err("INFLUX_URL is not set")
        sys.exit(1)
    if not cfg["influxdb"]["bucket"]:
        err("INFLUX_BUCKET is not set")
        sys.exit(1)
    
    # Validate Fronius config
    if not cfg["inverter"]["host"]:
        err("FRONIUS_INVERTER_HOST is not set")
        sys.exit(1)
    
    # Validate polling interval
    if cfg["polling"]["interval"] <= 0:
        err(f"POLLING_INTERVAL must be positive, got {cfg['polling']['interval']}")
        sys.exit(1)
    
    info("Configuration validation passed")

# -----------------------
# HTTP
# -----------------------
def base_url() -> str:
    proto = "https" if CFG["inverter"]["use_https"] else "http"
    return f"{proto}://{CFG['inverter']['host']}"

def fetch_json(path: str, retries: int = MAX_RETRIES, backoff: float = BACKOFF_MULTIPLIER) -> Optional[dict]:
    url = base_url() + path
    delay = 1.0
    for attempt in range(1, retries + 1):
        try:
            r = requests.get(url, timeout=REQUEST_TIMEOUT, verify=CFG["inverter"]["verify_ssl"])
            r.raise_for_status()
            return r.json()
        except requests.exceptions.Timeout:
            warn(f"{url} timeout (attempt {attempt}/{retries})")
            time.sleep(delay)
            delay *= backoff
        except requests.exceptions.ConnectionError as e:
            warn(f"{url} connection error (attempt {attempt}/{retries}): {e}")
            time.sleep(delay)
            delay *= backoff
        except requests.exceptions.HTTPError as e:
            warn(f"{url} HTTP error (attempt {attempt}/{retries}): {e}")
            time.sleep(delay)
            delay *= backoff
        except ValueError as e:
            err(f"{url} invalid JSON response: {e}")
            return None
        except Exception as e:
            err(f"{url} unexpected error (attempt {attempt}/{retries}): {e}")
            time.sleep(delay)
            delay *= backoff
    return None

# -----------------------
# Influx writing
# -----------------------
def write_influx(write_api, fields: Dict[str, Any]):
    if not fields:
        return
    p = Point("fronius_clean").time(now_utc(), WritePrecision.S)
    for tk, tv in CFG.get("tags", {}).items():
        p.tag(tk, str(tv))
    for fk, (fv, unit) in fields.items():
        if fv is not None:
            p.field(fk, fv)
            p.tag(f"{fk}_unit", unit)
    try:
        write_api.write(bucket=CFG["influxdb"]["bucket"], org=CFG["influxdb"]["org"], record=p)
    except Exception as e:
        err(f"Influx write failed: {e}")

# -----------------------
# Pretty output
# -----------------------
def vprint_summary(fields: Dict[str, Any]):
    if not VERBOSE:
        return

    def val(key):
        v = fields.get(key, (None,))[0]
        if v is None:
            return "—"
        # SOC is displayed with 1 decimal place, others with 2
        if key == "Battery_SOC":
            return f"{float(v):.1f}"
        else:
            return f"{float(v):.2f}"

    solar = fields.get("Solar_Produced_Current", (0,))[0]
    load = fields.get("Consumption_Current", (0,))[0]
    soc = fields.get("Battery_SOC", (0,))[0]
    grid_cons = fields.get("Grid_Consumption_Current", (0,))[0]
    grid_feed = fields.get("Grid_FeedIn_Current", (0,))[0]
    batt_c = fields.get("Battery_Charging", (0,))[0]
    batt_d = fields.get("Battery_Discharging", (0,))[0]

    grid_plus = colorize(f"+{grid_feed:.2f}", "green") if grid_feed > 0 else colorize("+0.00", "reset")
    grid_minus = colorize(f"-{grid_cons:.2f}", "red") if grid_cons > 0 else colorize("-0.00", "reset")
    batt_plus = colorize(f"+{batt_c:.2f}", "green") if batt_c > 0 else colorize("+0.00", "reset")
    batt_minus = colorize(f"-{batt_d:.2f}", "red") if batt_d > 0 else colorize("-0.00", "reset")

    line = (
        f"[{ts()}] "
        f"Solar={colorize(val('Solar_Produced_Current'),'yellow')} | "
        f"Load={colorize(val('Consumption_Current'),'magenta')} | "
        f"Grid{grid_plus}/{grid_minus}kW | "
        f"SOC={colorize(val('Battery_SOC'),'cyan')}% | "
        f"Batt{batt_plus}/{batt_minus}kW | "
        f"Auto={colorize(val('Autonomy_Percentage'),'blue')}% | "
        f"ConsTot={colorize(val('Consumption_Total'),'yellow')}kWh | "
        f"GridConsTot={colorize(val('Grid_Consumption_Total'),'red')}kWh | "
        f"GridFeedTot={colorize(val('Grid_FeedIn_Total'),'green')}kWh"
    )
    print_log(line)

# -----------------------
# Main loop
# -----------------------
def main_loop(write_api) -> None:
    """Main collection loop."""
    while True:
        loop_start = time.time()
        fields: Dict[str, Any] = {}

        powerflow = fetch_json("/solar_api/v1/GetPowerFlowRealtimeData.fcgi")
        meter_data = fetch_json("/solar_api/v1/GetMeterRealtimeData.cgi?Scope=Device&DeviceId=0")

        site_pf = powerflow.get("Body", {}).get("Data", {}).get("Site", {}) if powerflow else {}

        # --- Solar produced current ---
        pv_kw = kW_from_W(site_pf.get("P_PV"))
        fields["Solar_Produced_Current"] = (pv_kw, "kW")

        # --- Consumption current ---
        cons_kw = None
        if site_pf and site_pf.get("P_Load") is not None:
            cons_kw = round2(abs(float(site_pf["P_Load"])) / 1000.0)
        fields["Consumption_Current"] = (cons_kw, "kW")

        # --- Grid import/export ---
        gridP = site_pf.get("P_Grid")
        if gridP is not None:
            if gridP >= 0:
                fields["Grid_Consumption_Current"] = (kW_from_W(gridP), "kW")
                fields["Grid_FeedIn_Current"] = (0.0, "kW")
            else:
                fields["Grid_FeedIn_Current"] = (kW_from_W(-gridP), "kW")
                fields["Grid_Consumption_Current"] = (0.0, "kW")

        # --- Totals (fixed logic) ---
        if meter_data:
            data = meter_data.get("Body", {}).get("Data", {})
            sum_consumed = data.get("EnergyReal_WAC_Sum_Consumed")
            sum_produced = data.get("EnergyReal_WAC_Sum_Produced")

            # Correct mapping
            fields["Grid_Consumption_Total"] = (kWh_from_Wh(sum_consumed), "kWh")
            fields["Grid_FeedIn_Total"] = (kWh_from_Wh(sum_produced), "kWh")

            # Derived total site consumption (import + export)
            if sum_consumed is not None and sum_produced is not None:
                total_cons = safe_val(sum_consumed) + safe_val(sum_produced)
                fields["Consumption_Total"] = (kWh_from_Wh(total_cons), "kWh")

            # Lifetime solar production from inverter’s CumulationInverterData
            inv_cum = fetch_json(
                f"/solar_api/v1/GetInverterRealtimeData.cgi?Scope=Device&DeviceId={CFG['inverter']['device_id']}&DataCollection=CumulationInverterData"
            )
            if inv_cum:
                total_energy = inv_cum.get("Body", {}).get("Data", {}).get("TOTAL_ENERGY", {}).get("Value")
                fields["Solar_Produced_Total"] = (kWh_from_Wh(total_energy), "kWh")

        # --- Battery ---
        if powerflow:
            invs = powerflow.get("Body", {}).get("Data", {}).get("Inverters", {})
            for _, inv in invs.items():
                if "SOC" in inv:
                    fields["Battery_SOC"] = (round1(inv["SOC"]), "%")
                    break

        # --- Battery charge/discharge ---
        if "P_Akku" in site_pf:
            p_akku = site_pf["P_Akku"]
            if p_akku < 0:
                fields["Battery_Charging"] = (kW_from_W(-p_akku), "kW")
                fields["Battery_Discharging"] = (0.0, "kW")
            elif p_akku > 0:
                fields["Battery_Discharging"] = (kW_from_W(p_akku), "kW")
                fields["Battery_Charging"] = (0.0, "kW")
            else:
                fields["Battery_Charging"] = (0.0, "kW")
                fields["Battery_Discharging"] = (0.0, "kW")

        # --- Autonomy ---
        auto = site_pf.get("rel_Autonomy")
        if auto is not None:
            fields["Autonomy_Percentage"] = (round2(auto), "%")

        # --- Logged timestamp ---
        fields["Logged_At"] = (int(time.time()), "s")

        write_influx(write_api, fields)
        vprint_summary(fields)

        elapsed = time.time() - loop_start
        time.sleep(max(0.0, CFG["polling"]["interval"] - elapsed))

def main() -> None:
    """Initialize and run the collector with proper resource cleanup."""
    influx = InfluxDBClient(url=CFG["influxdb"]["url"], token=CFG["influxdb"]["token"], org=CFG["influxdb"]["org"])
    try:
        write_api = influx.write_api(write_options=SYNCHRONOUS)
        main_loop(write_api)
    finally:
        influx.close()
        info("InfluxDB connection closed")

# -----------------------
# Entry
# -----------------------
if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("-v", "--verbose", action="store_true")
    parser.add_argument("--no-color", action="store_true", help="disable colorized terminal output")
    args = parser.parse_args()
    VERBOSE = args.verbose
    USE_COLOR = not args.no_color
    CFG = load_config_from_env()
    validate_config(CFG)
    print_banner()
    info("🚀 Fronius Collector started (env-driven config)")
    main()