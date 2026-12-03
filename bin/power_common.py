"""Shared hardware-agnostic power, backlight, GPU, and desktop sensor helpers."""

import glob
import json
import os
import re
import shutil
import subprocess
import time

MAX_NAME_LEN = 24
_UNSAFE_CHARS_RE = re.compile(r"[<>|:\x00-\x1f\x7f]+")

_CPU_HWMON_NAMES = frozenset({
    "zenpower",
    "amd_energy",
    "k10temp",
    "coretemp",
    "fam15h_power",
})
_GPU_HWMON_NAMES = frozenset({"amdgpu", "nouveau", "xe", "i915"})


def sysfs_dir():
    return os.environ.get("POWER_GRAPH_SYSFS", "/sys/class/power_supply")


def hwmon_dir():
    return os.environ.get("POWER_GRAPH_HWMON", "/sys/class/hwmon")


def powercap_dir():
    return os.environ.get("POWER_GRAPH_POWERCAP", "/sys/class/powercap")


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


def runtime_dir():
    return os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"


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
    val = read_int(os.path.join(runtime_dir(), "gpu_busy_percent"))
    if val is not None:
        return val
    for path in sorted(glob.glob(os.path.join(drm_dir(), "card*", "device", "gpu_busy_percent"))):
        val = read_int(path)
        if val is not None:
            return val
    return None


def _hwmon_power_channels(hdir):
    """Return list of (label_lower, uw) tuples for a single hwmon directory."""
    channels = []
    seen = set()
    for pattern in ("power*_input", "power*_average"):
        for path in sorted(glob.glob(os.path.join(hdir, pattern))):
            prefix = os.path.basename(path).split("_", 1)[0]
            if prefix in seen:
                continue
            uw = read_int(path)
            if uw is None:
                continue
            seen.add(prefix)
            label = read_text(os.path.join(hdir, f"{prefix}_label")).lower()
            channels.append((label, uw))
    return channels


def _iter_hwmon():
    root = hwmon_dir()
    try:
        entries = sorted(os.listdir(root))
    except OSError:
        return
    for name in entries:
        hdir = os.path.join(root, name)
        if os.path.isdir(hdir):
            yield read_text(os.path.join(hdir, "name")).lower(), hdir


def _read_system_total_w():
    candidates = []
    for hw_name, hdir in _iter_hwmon():
        for label, uw in _hwmon_power_channels(hdir):
            if "system total" in label or "total system" in label or label == "pstr":
                priority = 0 if hw_name.startswith("macsmc") else 1
                candidates.append((priority, uw))
    if not candidates:
        return None
    candidates.sort(key=lambda item: item[0])
    return round(abs(candidates[0][1]) / 1e6, 2)


def _read_cpu_hwmon_w():
    for hw_name, hdir in _iter_hwmon():
        if hw_name not in _CPU_HWMON_NAMES:
            continue
        channels = _hwmon_power_channels(hdir)
        if not channels:
            continue
        for label, uw in channels:
            if any(tok in label for tok in ("package", "ppt", "tdie", "esocket")):
                return round(abs(uw) / 1e6, 2)
        svi_core = [uw for label, uw in channels if "svi2_p_core" in label]
        svi_soc = [uw for label, uw in channels if "svi2_p_soc" in label]
        if svi_core or svi_soc:
            total_uw = (svi_core[0] if svi_core else 0) + (svi_soc[0] if svi_soc else 0)
            return round(abs(total_uw) / 1e6, 2)
        for label, uw in channels:
            if "core" in label:
                return round(abs(uw) / 1e6, 2)
        return round(abs(channels[0][1]) / 1e6, 2)
    return None


def _rapl_state_path():
    base = runtime_dir()
    if not os.path.isdir(base):
        base = "/tmp"
    return os.path.join(base, f"omarchy-power-graph-rapl-{os.getuid()}.json")


def _read_rapl_cpu_w():
    rapl_dir = os.path.join(powercap_dir(), "intel-rapl:0")
    energy_path = os.path.join(rapl_dir, "energy_uj")
    energy_uj = read_int(energy_path)
    if energy_uj is None:
        return None
    max_uj = read_int(os.path.join(rapl_dir, "max_energy_range_uj"), 0)

    state_file = _rapl_state_path()
    now = time.monotonic()
    prev = None
    try:
        with open(state_file, encoding="utf-8") as f:
            prev = json.load(f)
    except (OSError, ValueError):
        prev = None

    def _compute(p_ts, p_e, c_ts, c_e):
        dt = c_ts - p_ts
        if not (0.15 <= dt <= 60.0):
            return None
        de = c_e - p_e
        if de < 0 and max_uj and max_uj > 0:
            de += max_uj
        if de < 0:
            return None
        return round((de / 1e6) / dt, 2)

    watts = None
    if isinstance(prev, dict) and "ts" in prev and "energy_uj" in prev:
        watts = _compute(float(prev["ts"]), int(prev["energy_uj"]), now, energy_uj)

    try:
        os.makedirs(os.path.dirname(state_file), exist_ok=True)
        with open(state_file, "w", encoding="utf-8") as f:
            json.dump({"ts": now, "energy_uj": energy_uj}, f)
    except OSError:
        pass

    if watts is None and os.environ.get("POWER_GRAPH_NO_SLEEP") != "1":
        # Cold RAPL read: take a brief delta sample so first --live works cleanly.
        time.sleep(0.2)
        now2 = time.monotonic()
        energy2 = read_int(energy_path)
        if energy2 is not None:
            watts = _compute(now, energy_uj, now2, energy2)
            try:
                with open(state_file, "w", encoding="utf-8") as f:
                    json.dump({"ts": now2, "energy_uj": energy2}, f)
            except OSError:
                pass
    return watts


def _read_gpu_hwmon_w():
    total_uw = 0
    found = False
    for hw_name, hdir in _iter_hwmon():
        if hw_name not in _GPU_HWMON_NAMES:
            continue
        uw = read_int(os.path.join(hdir, "power1_average"))
        if uw is None:
            uw = read_int(os.path.join(hdir, "power1_input"))
        if uw is not None:
            total_uw += abs(uw)
            found = True
    return round(total_uw / 1e6, 2) if found else None


def _read_nvidia_smi():
    cmd = os.environ.get("POWER_GRAPH_NVIDIA_SMI") or shutil.which("nvidia-smi")
    if not cmd:
        return None, None
    try:
        res = subprocess.run(
            [cmd, "--query-gpu=power.draw,utilization.gpu", "--format=csv,noheader,nounits"],
            capture_output=True,
            text=True,
            timeout=1.5,
        )
    except (OSError, subprocess.SubprocessError):
        return None, None
    if res.returncode != 0:
        return None, None

    total_w = 0.0
    have_w = False
    max_util = None
    for line in res.stdout.splitlines():
        parts = [p.strip() for p in line.split(",")]
        if not parts:
            continue
        pw = read_float(parts[0])
        if pw is not None:
            total_w += max(0.0, pw)
            have_w = True
        if len(parts) > 1:
            ut = read_float(parts[1])
            if ut is not None:
                max_util = ut if max_util is None else max(max_util, ut)

    gpu_w = round(total_w, 2) if have_w else None
    gpu_pct = round(max_util) if max_util is not None else None
    return gpu_w, gpu_pct


def read_desktop_power():
    """Probe system-total or CPU+GPU desktop sensors when no battery exists."""
    gpu_pct = read_gpu_pct()

    sys_w = _read_system_total_w()
    if sys_w is not None:
        return {
            "source": "System Total",
            "watts": sys_w,
            "cpu_w": None,
            "gpu_w": None,
            "gpu_pct": gpu_pct,
        }

    cpu_w = _read_cpu_hwmon_w()
    if cpu_w is None:
        cpu_w = _read_rapl_cpu_w()

    gpu_w = _read_gpu_hwmon_w()
    if gpu_w is None:
        nv_w, nv_pct = _read_nvidia_smi()
        gpu_w = nv_w
        if gpu_pct is None and nv_pct is not None:
            gpu_pct = nv_pct

    if cpu_w is None and gpu_w is None:
        return None

    total_w = round((cpu_w or 0.0) + (gpu_w or 0.0), 2)
    if cpu_w is not None and gpu_w is not None:
        source = "CPU+GPU"
    elif cpu_w is not None:
        source = "CPU"
    else:
        source = "GPU"

    return {
        "source": source,
        "watts": total_w,
        "cpu_w": cpu_w,
        "gpu_w": gpu_w,
        "gpu_pct": gpu_pct,
    }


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
        desktop = read_desktop_power()
        if desktop is None:
            return {
                "has_power": False,
                "has_battery": False,
                "mode": "none",
                "source": "",
                "battery_count": 0,
                "status": "Unknown",
                "watts": None,
                "signed_watts": None,
                "cpu_w": None,
                "gpu_w": None,
                "gpu_pct": None,
                "voltage_v": None,
                "current_a": None,
                "capacity": None,
                "energy_uwh": None,
                "brightness_pct": bright,
            }
        w = desktop["watts"]
        return {
            "has_power": True,
            "has_battery": False,
            "mode": "desktop",
            "source": desktop["source"],
            "battery_count": 0,
            "status": "Desktop",
            "watts": w,
            "signed_watts": -w if w is not None else None,
            "cpu_w": desktop["cpu_w"],
            "gpu_w": desktop["gpu_w"],
            "gpu_pct": desktop["gpu_pct"],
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
        "has_power": True,
        "has_battery": True,
        "mode": "battery",
        "source": "Battery",
        "battery_count": len(batteries),
        "status": status,
        "watts": watts,
        "signed_watts": signed_watts,
        "cpu_w": None,
        "gpu_w": None,
        "gpu_pct": read_gpu_pct(),
        "voltage_v": voltage_v,
        "current_a": current_a,
        "capacity": capacity,
        "energy_uwh": energy_uwh,
        "brightness_pct": bright,
    }
