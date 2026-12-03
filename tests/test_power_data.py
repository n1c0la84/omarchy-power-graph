"""Unit tests for hardware-agnostic sysfs discovery, bucketing, and sanitization."""

import csv
import datetime as dt
import importlib.machinery
import importlib.util
import os
import sys
import tempfile
import unittest

BIN_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "bin"))
sys.path.insert(0, BIN_DIR)

import power_common as pc


def _load_script(name, filename):
    path = os.path.join(BIN_DIR, filename)
    loader = importlib.machinery.SourceFileLoader(name, path)
    spec = importlib.util.spec_from_loader(name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


power_data_mod = _load_script("power_data_mod", "power-data")
power_logger_mod = _load_script("power_logger_mod", "power-logger")


class PowerGraphTestBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.sysfs = os.path.join(self.tmp.name, "power_supply")
        self.backlight = os.path.join(self.tmp.name, "backlight")
        self.drm = os.path.join(self.tmp.name, "drm")
        self.state = os.path.join(self.tmp.name, "state")
        self.extra_drain = os.path.join(self.tmp.name, "extra_drain")
        self.extra_sleep = os.path.join(self.tmp.name, "extra_sleep.csv")
        os.makedirs(self.sysfs)
        os.makedirs(self.backlight)
        os.makedirs(self.drm)
        os.makedirs(self.state)

        self._old_env = {}
        overrides = {
            "POWER_GRAPH_SYSFS": self.sysfs,
            "POWER_GRAPH_BACKLIGHT": self.backlight,
            "POWER_GRAPH_DRM": self.drm,
            "POWER_GRAPH_STATE_DIR": self.state,
            "POWER_GRAPH_EXTRA_DRAIN_DIR": self.extra_drain,
            "POWER_GRAPH_EXTRA_SLEEP_CSV": self.extra_sleep,
        }
        for k, v in overrides.items():
            self._old_env[k] = os.environ.get(k)
            os.environ[k] = v

    def tearDown(self):
        for k, prev in self._old_env.items():
            if prev is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = prev
        self.tmp.cleanup()

    def write_battery(self, name, attrs):
        d = os.path.join(self.sysfs, name)
        os.makedirs(d, exist_ok=True)
        for k, v in attrs.items():
            with open(os.path.join(d, k), "w", encoding="utf-8") as f:
                f.write(str(v) + "\n")

    def write_backlight(self, name, cur, mx):
        d = os.path.join(self.backlight, name)
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "brightness"), "w", encoding="utf-8") as f:
            f.write(str(cur) + "\n")
        with open(os.path.join(d, "max_brightness"), "w", encoding="utf-8") as f:
            f.write(str(mx) + "\n")


class TestHardwareDetection(PowerGraphTestBase):
    def test_x86_acpi_power_now_battery(self):
        self.write_battery("BAT0", {
            "type": "Battery",
            "present": "1",
            "status": "Discharging",
            "power_now": "7450000",
            "voltage_now": "15400000",
            "energy_now": "45000000",
            "energy_full": "50000000",
            "capacity": "90",
        })
        self.write_backlight("intel_backlight", 250, 1000)

        live = pc.read_live()
        self.assertTrue(live["has_battery"])
        self.assertEqual(live["battery_count"], 1)
        self.assertEqual(live["status"], "Discharging")
        self.assertEqual(live["watts"], 7.45)
        self.assertEqual(live["signed_watts"], -7.45)
        self.assertEqual(live["voltage_v"], 15.4)
        self.assertEqual(live["capacity"], 90)
        self.assertEqual(live["brightness_pct"], 25)

    def test_arm_macsmc_current_times_voltage(self):
        self.write_battery("macsmc-battery", {
            "type": "Battery",
            "present": "1",
            "status": "Charging",
            "current_now": "1500000",
            "voltage_now": "12500000",
            "charge_now": "3000000",
            "charge_full": "4000000",
            "capacity": "75",
        })
        live = pc.read_live()
        self.assertTrue(live["has_battery"])
        self.assertEqual(live["status"], "Charging")
        self.assertEqual(live["watts"], 18.75)
        self.assertEqual(live["signed_watts"], 18.75)
        self.assertEqual(live["energy_uwh"], 37500000)

    def test_dual_battery_and_skip_hid_device(self):
        self.write_battery("BAT0", {
            "type": "Battery",
            "present": "1",
            "status": "Discharging",
            "power_now": "3000000",
            "voltage_now": "12000000",
            "energy_full": "24000000",
            "capacity": "50",
        })
        self.write_battery("BAT1", {
            "type": "Battery",
            "present": "1",
            "status": "Discharging",
            "power_now": "4500000",
            "voltage_now": "12000000",
            "energy_full": "48000000",
            "capacity": "80",
        })
        # Peripheral mouse battery must be ignored
        self.write_battery("hidpp_battery_0", {
            "type": "Battery",
            "scope": "Device",
            "present": "1",
            "status": "Discharging",
            "capacity": "10",
        })
        live = pc.read_live()
        self.assertEqual(live["battery_count"], 2)
        self.assertEqual(live["watts"], 7.5)
        self.assertEqual(live["capacity"], 70)

    def test_desktop_without_battery(self):
        self.write_battery("AC", {"type": "Mains", "online": "1"})
        live = pc.read_live()
        self.assertFalse(live["has_battery"])
        self.assertIsNone(live["watts"])


class TestHistoryAndSafety(PowerGraphTestBase):
    def test_bucketing_gap_discharging_summary_and_sanitization(self):
        self.write_battery("BAT0", {
            "type": "Battery",
            "present": "1",
            "status": "Discharging",
            "power_now": "6000000",
            "voltage_now": "15000000",
            "capacity": "80",
        })
        now = 1796280000.0
        csv_path = os.path.join(self.state, "drain-2026-12.csv")
        rows = [
            (now - 3000, "Discharging", 6.0, 5.0, 7.0, 84, 30, 20, 900, 3, "chrome:15|<img src=x>:10"),
            (now - 2940, "Discharging", 8.0, 7.0, 9.0, 83, 30, 40, 1100, 5, "<b>evil</b>:12|chrome:8"),
            # Sleep gap > 5 min (and a charging interval that must not distort avg_w/min_w)
            (now - 600, "Charging", 25.0, 20.0, 30.0, 78, 30, 10, 800, 1, "cc1plus:5"),
            (now - 120, "Discharging", 5.0, 4.5, 5.5, 80, 25, 12, 700, 1, "kitty:4"),
        ]
        with open(csv_path, "w", encoding="utf-8", newline="") as f:
            writer = csv.writer(f)
            writer.writerow(["time", "status", "w_avg", "w_min", "w_max", "capacity", "brightness_pct", "cpu_pct", "cpu_mhz", "gpu_pct", "top"])
            for r in rows:
                t_iso = dt.datetime.fromtimestamp(r[0]).isoformat(timespec="seconds")
                writer.writerow([t_iso, *r[1:]])

        with open(os.path.join(self.state, "sleep.csv"), "w", encoding="utf-8", newline="") as f:
            writer = csv.writer(f)
            writer.writerow(["start", "minutes", "watts"])
            writer.writerow(["2026-12-03T01:00:00", "420", "0.28"])

        payload = power_data_mod.build_payload("6h", now_ts=now)
        self.assertEqual(payload["summary"]["avg_w"], 6.33)
        self.assertEqual(payload["summary"]["min_w"], 5.0)
        self.assertEqual(payload["summary"]["max_w"], 30.0)
        self.assertEqual(payload["last_sleep"]["watts"], 0.28)
        self.assertEqual(payload["last_sleep"]["mins"], 420)
        self.assertTrue(any(p["gap"] for p in payload["points"]))

        all_tops = " ".join(p["top"] for p in payload["points"])
        self.assertNotIn("<", all_tops)
        self.assertNotIn(">", all_tops)
        self.assertIn("evil", all_tops)

    def test_logger_sleep_drain_detection(self):
        # 2 hours (7200 s) suspend while discharging 1.60 Wh -> 0.80 W sleep
        t0_wall = 1796256000.0
        prev_snap = {
            "wall": t0_wall,
            "mono": 100.0,
            "status": "Discharging",
            "energy_uwh": 40_000_000,
        }
        cur_snap = {
            "wall": t0_wall + 7205.0,
            "mono": 105.0,
            "status": "Discharging",
            "energy_uwh": 38_400_000,
        }
        power_logger_mod.record_sleep_if_needed(prev_snap, cur_snap)
        last = power_data_mod.read_last_sleep()
        self.assertIsNotNone(last)
        self.assertEqual(last["mins"], 120)
        self.assertEqual(last["watts"], 0.8)


if __name__ == "__main__":
    unittest.main()
