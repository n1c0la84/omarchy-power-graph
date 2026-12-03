# Power Graph (`nicola.power-graph`)

Hardware-agnostic live wattage readout and interactive per-process power drain
graph widget for the Omarchy shell.

## Features

- **Hardware-agnostic sysfs & desktop sensor discovery:** scans
  `/sys/class/power_supply/*` for internal batteries (`scope != Device`),
  supporting `power_now` (most x86 ACPI laptops), `current_now * voltage_now`
  (ARM, Qualcomm Snapdragon, Apple Silicon `macsmc`), and multi-battery setups
  (`BAT0 + BAT1`). On desktops with no battery, automatically falls back to
  total-system `hwmon` sensors (`macsmc_hwmon` / `System Total` / `PSTR`) or
  CPU + GPU sensors (`zenpower`/`amd_energy`/`coretemp`/Intel RAPL + `amdgpu`/
  `nvidia-smi`). Only hides if no battery and no power sensor exist.
- **Built-in background logger (`bin/power-logger`):** starts automatically
  with the widget (singleton via `flock`), samples every 5 s, writes one minute
  summary to `~/.local/state/omarchy-power-graph/drain-YYYY-MM.csv`, and
  records suspend energy drain into `sleep.csv` using wall-vs-monotonic clock
  skew.
- **Interactive graph popup:**
  - `1h` / `6h` / `24h` / `7d` ranges (`←` / `→` keys)
  - Solid curve in discharge, dashed in charge, shaded min–max wattage band,
    and dotted battery percentage overlay
  - Hover inspector showing exact time, min–max watts, CPU%, GPU% (when exposed),
    screen brightness%, and the **top 3 CPU processes** for that window
  - Battery-only period average, peak draw, and last sleep drain summary
- **Translations:** English and Italian (`i18n/`), following Omarchy shell
  language & number formatting live.

## Install

```bash
omarchy plugin add https://github.com/n1c0la84/omarchy-power-graph.git --enable
omarchy restart shell
```

Click the bolt + wattage widget in the bar to open the graph (`←`/`→` switches
time ranges, `Esc` closes), or right-click to refresh immediately.

## IPC

```bash
omarchy-shell nicola.power-graph toggle|open|close|refresh
```

## State files

- `~/.local/state/omarchy-power-graph/drain-YYYY-MM.csv`
- `~/.local/state/omarchy-power-graph/sleep.csv`

If no local history exists yet, `bin/power-data` also reads existing
`~/.local/state/book4-drain/drain-*.csv` and `/var/log/book4-sleep.csv` files if
present.
