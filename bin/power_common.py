"""Shared hardware-agnostic power, backlight, GPU, and CSV helpers."""

import glob
import os
import re

MAX_NAME_LEN = 24
_UNSAFE_CHARS_RE = re.compile(r"[<>|:\x00-\x1f\x7f]+")


def sysfs_dir():
    return os.environ.get("POWER_GRAPH_SYSFS", "/sys/class/power_supply")


def backlight_dir():
    return os.environ.get("POWER_GRAPH_BACKLIGHT", "/sys/class/backlight")


def drm_dir():
    return os.environ.get("POWER_GRAPH_DRM", "/sys/class/drm")


def state_dir():
    return os.path.expanduser(
        os.environ.get("POWER_GRAPH_STATE_DIR", "~/.local/state/omarchy-power-graph")
    )


def extra_drain_dir():
    return os.path.expanduser(
        os.environ.get("POWER_GRAPH_EXTRA_DRAIN_DIR", "~/.local/state/book4-drain")
    )


def extra_sleep_csv():
    return os.path.expanduser(
        os.environ.get("POWER_GRAPH_EXTRA_SLEEP_CSV", "/var/log/book4-sleep.csv")
    )


def read_text(path, default=""):
    try:
        with open(path, encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return default


def read_int(path, default=None):
    val = read_text(path)
    if not val:
        return default
    try:
        return int(val)
    except ValueError:
        return default


def read_float(val, default=None):
    if val is None or val == "":
        return default
    try:
        return float(val)
    except ValueError:
        return default


def sanitize_name(name):
    """Strip markup/delimiter characters and cap process-name length."""
    cleaned = _UNSAFE_CHARS_RE.sub("", str(name or ""))
    return " ".join(cleaned.split())[:MAX_NAME_LEN]


def find_system_batteries():
    """Return telemetry dicts for present non-peripheral batteries."""
    root = sysfs_dir()
    batteries = []
    try:
        entries = sorted(os.listdir(root))
    except OSError:
        return batteries

    for name in entries:
        bdir = os.path.join(root, name)
        if not os.path.isdir(bdir):
            continue
        if read_text(os.path.join(bdir, "type")) != "Battery":
            continue
        if read_text(os.path.join(bdir, "present"), "1") == "0":
            continue
        if read_text(os.path.join(bdir, "scope")) == "Device":
            continue

        status = read_text(os.path.join(bdir, "status"), "Unknown") or "Unknown"
        vol_uv = read_int(os.path.join(bdir, "voltage_now"))
        pwr_uw = read_int(os.path.join(bdir, "power_now"))
        cur_ua = read_int(os.path.join(bdir, "current_now"))

        if pwr_uw is not None:
            power_uw = abs(pwr_uw)
        elif cur_ua is not None and vol_uv is not None:
            power_uw = abs(cur_ua) * vol_uv // 1_000_000
        else:
            power_uw = None

        energy_now = read_int(os.path.join(bdir, "energy_now"))
        energy_full = read_int(os.path.join(bdir, "energy_full"))
        charge_now = read_int(os.path.join(bdir, "charge_now"))
        charge_full = read_int(os.path.join(bdir, "charge_full"))

        if energy_now is not None:
            energy_uwh = energy_now
            full_uwh = energy_full
        elif charge_now is not None and vol_uv is not None:
            energy_uwh = charge_now * vol_uv // 1_000_000
            full_uwh = (charge_full * vol_uv // 1_000_000) if charge_full is not None else None
        else:
            energy_uwh = None
            full_uwh = energy_full if energy_full is not None else charge_full

        batteries.append({
            "name": name,
            "status": status,
            "power_uw": power_uw,
            "vol_uv": vol_uv,
            "cur_ua": abs(cur_ua) if cur_ua is not None else None,
            "energy_uwh": energy_uwh,
            "full_uwh": full_uwh,
            "cap": read_int(os.path.join(bdir, "capacity")),
        })
    return batteries


def read_brightness_pct():
    root = backlight_dir()
    try:
        entries = sorted(os.listdir(root))
    except OSError:
        return None
    for name in entries:
        bdir = os.path.join(root, name)
        cur = read_int(os.path.join(bdir, "brightness"))
        mx = read_int(os.path.join(bdir, "max_brightness"))
        if cur is not None and mx and mx > 0:
            return round(100.0 * cur / mx)
    return None


def read_gpu_pct():
    runtime_dir = os.environ.get("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")
    val = read_int(os.path.join(runtime_dir, "gpu_busy_percent"))
    if val is not None:
        return val
    for path in sorted(glob.glob(os.path.join(drm_dir(), "card*", "device", "gpu_busy_percent"))):
        val = read_int(path)
        if val is not None:
            return val
    return None


def _aggregate_status(batteries):
    statuses = [b["status"] for b in batteries]
    if "Charging" in statuses:
        return "Charging"
    if "Discharging" in statuses:
        return "Discharging"
    for candidate in ("Full", "Not charging"):
        if candidate in statuses:
            return candidate
    return statuses[0] if statuses else "Unknown"


def read_live():
    batteries = find_system_batteries()
    bright = read_brightness_pct()
    if not batteries:
        return {
            "has_battery": False,
            "battery_count": 0,
            "status": "Unknown",
            "watts": None,
            "signed_watts": None,
            "voltage_v": None,
            "current_a": None,
            "capacity": None,
            "energy_uwh": None,
            "brightness_pct": bright,
        }

    status = _aggregate_status(batteries)
    uw_vals = [b["power_uw"] for b in batteries if b["power_uw"] is not None]
    watts = round(sum(uw_vals) / 1e6, 2) if uw_vals else None

    if watts is None:
        signed_watts = None
    elif status == "Charging":
        signed_watts = watts
    elif status == "Discharging":
        signed_watts = -watts
    else:
        signed_watts = 0.0

    vol_vals = [b["vol_uv"] for b in batteries if b["vol_uv"] is not None]
    voltage_v = round((sum(vol_vals) / len(vol_vals)) / 1e6, 2) if vol_vals else None

    cur_vals = [b["cur_ua"] for b in batteries if b["cur_ua"] is not None]
    if cur_vals:
        current_a = round(sum(cur_vals) / 1e6, 2)
    elif watts is not None and voltage_v:
        current_a = round(watts / voltage_v, 2)
    else:
        current_a = None

    cap_weighted_num = 0.0
    cap_weighted_den = 0.0
    for b in batteries:
        if b["cap"] is None:
            continue
        w = b["full_uwh"] if b["full_uwh"] and b["full_uwh"] > 0 else 1
        cap_weighted_num += b["cap"] * w
        cap_weighted_den += w
    capacity = round(cap_weighted_num / cap_weighted_den) if cap_weighted_den > 0 else None

    e_vals = [b["energy_uwh"] for b in batteries if b["energy_uwh"] is not None]
    energy_uwh = sum(e_vals) if e_vals else None

    return {
        "has_battery": True,
        "battery_count": len(batteries),
        "status": status,
        "watts": watts,
        "signed_watts": signed_watts,
        "voltage_v": voltage_v,
        "current_a": current_a,
        "capacity": capacity,
        "energy_uwh": energy_uwh,
        "brightness_pct": bright,
    }
