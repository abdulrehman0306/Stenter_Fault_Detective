"""Stage 2 demo: the PLC runs the twin through a normal day and an emergency stop.

Needs the stack running with a fresh, cold twin in real time (speed factor 1),
so the PLC timers and the PI controller see the machine at its true speed:
    docker compose up -d --force-recreate
Then:
    python -m plc.demo_stage2

Part 1: reset, start, heat-up, production, stop, cool-down.
Part 2: warm start, production, e-stop pressed, released, safety reset, PLC reset.
Writes results/stage2/*.csv and the plots.
"""

import sys
import time
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import pandas as pd

import settings
from plc.link import STATE_NAMES, PlantLink

RESULTS_DIR = Path(__file__).resolve().parent.parent / "results" / "stage2"
RECORD_PERIOD_S = 1.0          # real seconds between samples

SERIES_COLOURS = ["#257de0", "#f47230", "#00b894"]
TEXT_GREY = "#666666"
LIMIT_GREY = "#444444"
GRID_GREY = "#e5e5e5"


class Recorder:
    """Samples PLC status and twin readings, and notes the events of the demo."""

    def __init__(self, link):
        self.link = link
        self.rows = []
        self.events = []

    def sample(self):
        status = self.link.plc_status()
        twin = self.link.twin_readings()
        row = {"sim_time_s": twin["sim_time_s"]}
        row.update({key: status[key] for key in ("state", "state_name", "trip_code", "trip_name",
                                                 "zone_temp_c", "burner_output_pct", "warning_bits",
                                                 "fan_run_cmd", "burner_enable", "chain_run_cmd")})
        row.update({key: twin[key] for key in ("zone_t1_c", "zone_t2_c", "zone_t3_c", "fan_speed_fb_rpm",
                                               "fan_current_a", "burner_firing_fb_pct", "chain_left_m_per_min",
                                               "chain_right_m_per_min", "damper_pos_pct", "estop_released",
                                               "safety_relay_ok", "fan_running_fb")})
        self.rows.append(row)
        return row

    def note(self, text):
        sim_time_s = self.link.twin_readings()["sim_time_s"]
        self.events.append((sim_time_s, text))
        print(f"  sim {sim_time_s / 60:6.1f} min  {text}", flush=True)

    def record_until(self, condition, timeout_s):
        """Sample until condition(row) is true. Output: True if it happened in time."""
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            row = self.sample()
            if condition(row):
                return True
            time.sleep(RECORD_PERIOD_S)
        return False

    def record_for(self, seconds):
        self.record_until(lambda row: False, seconds)

    def table(self):
        return pd.DataFrame(self.rows)


def normal_day(link):
    rec = Recorder(link)
    rec.note("operator presses reset")
    link.command("reset")
    rec.record_until(lambda r: r["state_name"] == "IDLE", 5)
    rec.note("operator presses start")
    link.command("start")
    assert rec.record_until(lambda r: r["state_name"] == "RUNNING", 3600), "did not reach RUNNING"
    rec.note("PLC: zone at temperature, chain started (RUNNING)")
    rec.record_for(600)
    rec.note("operator presses stop")
    link.command("stop")
    assert rec.record_until(lambda r: r["state_name"] == "STOPPED", 3600), "did not reach STOPPED"
    rec.note("PLC: zone below 80 C, fan stopped (STOPPED)")
    rec.record_for(5)
    return rec


def emergency_stop(link):
    rec = Recorder(link)
    link.set_zone_temp(176.0)          # warm start, so the demo does not repeat the heat-up
    link.command("reset")
    rec.record_until(lambda r: r["state_name"] == "IDLE", 5)
    rec.note("warm start: zone at 176 C, operator presses start")
    link.command("start")
    assert rec.record_until(lambda r: r["state_name"] == "RUNNING", 600), "did not reach RUNNING"
    rec.note("RUNNING")
    rec.record_for(60)
    rec.note("someone presses the e-stop")
    link.press_estop(True)
    rec.record_for(60)
    rec.note("e-stop pulled out again (safety relay stays off)")
    link.press_estop(False)
    rec.record_for(10)
    rec.note("PLC reset pressed before the safety reset: refused")
    link.command("reset")
    rec.record_for(3)
    rec.note("safety reset button pressed")
    link.press_safety_reset()
    # The operator waits until the fan stands still and the PLC shows no
    # active interlock any more (it polls the twin every 100 ms).
    rec.record_until(lambda r: r["fan_speed_fb_rpm"] < 50 and r["safety_relay_ok"]
                     and link.plc_status()["interlock_bits"] == 0, 300)
    rec.note("fan stopped, no interlock active: operator presses reset")
    link.command("reset")
    rec.record_until(lambda r: r["state_name"] == "STOPPED", 10)
    rec.record_for(3)
    return rec


def style_axis(ax, ylabel):
    ax.set_ylabel(ylabel, color=TEXT_GREY)
    ax.grid(True, color=GRID_GREY, linewidth=0.8)
    ax.tick_params(colors=TEXT_GREY)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        ax.spines[side].set_color(GRID_GREY)


def plot_run(rec, path, title, x_in_minutes):
    run = rec.table()
    start_s = run["sim_time_s"].iloc[0]
    if x_in_minutes:
        x = (run["sim_time_s"] - start_s) / 60.0
        x_label = "Simulated time (min)"
        event_x = [((t - start_s) / 60.0, text) for t, text in rec.events]
    else:
        x = run["sim_time_s"] - start_s
        x_label = "Simulated time (s)"
        event_x = [(t - start_s, text) for t, text in rec.events]

    fig, axes = plt.subplots(5, 1, figsize=(11, 13), sharex=True)

    ax = axes[0]
    state_order = [2, 4, 3, 6, 11, 7, 9]
    level = run["state"].map({s: i for i, s in enumerate(state_order)})
    ax.step(x, level, where="post", color=SERIES_COLOURS[0], linewidth=1.5)
    ax.set_yticks(range(len(state_order)), [STATE_NAMES[s] for s in state_order])
    style_axis(ax, "PLC state")
    ax.set_title(title, loc="left")

    ax = axes[1]
    for i, name in enumerate(["zone_t1_c", "zone_t2_c", "zone_t3_c"]):
        ax.plot(x, run[name], color=SERIES_COLOURS[i], linewidth=1.2, label=f"T{i + 1}")
    ax.axhline(settings.ZONE_SETPOINT_C, color=LIMIT_GREY, linestyle="--", linewidth=1.0)
    ax.text(x.iloc[0], settings.ZONE_SETPOINT_C, " set point", color=LIMIT_GREY, fontsize=8, va="bottom")
    ax.legend(loc="lower right", frameon=False, ncol=3)
    style_axis(ax, "Zone temperature (C)")

    ax = axes[2]
    ax.plot(x, run["burner_firing_fb_pct"], color=SERIES_COLOURS[0], linewidth=1.2, label="burner firing")
    ax.plot(x, run["damper_pos_pct"], color=SERIES_COLOURS[1], linewidth=1.2, label="damper position")
    ax.set_ylim(-5, 110)
    ax.legend(loc="upper right", frameon=False)
    style_axis(ax, "Burner and damper (%)")

    ax = axes[3]
    ax.plot(x, run["fan_speed_fb_rpm"], color=SERIES_COLOURS[0], linewidth=1.2)
    style_axis(ax, "Fan speed (rpm)")

    ax = axes[4]
    ax.plot(x, run["chain_left_m_per_min"], color=SERIES_COLOURS[0], linewidth=1.2, label="left chain")
    ax.plot(x, run["chain_right_m_per_min"], color=SERIES_COLOURS[1], linewidth=1.0, linestyle="--",
            label="right chain")
    ax.legend(loc="upper right", frameon=False)
    style_axis(ax, "Chain speed (m/min)")
    ax.set_xlabel(x_label, color=TEXT_GREY)

    for ax in axes:
        for event_time, _ in event_x:
            ax.axvline(event_time, color=GRID_GREY, linewidth=1.2, zorder=0)
    for number, (event_time, _) in enumerate(event_x, start=1):
        axes[0].text(event_time, 1.0, f" {number}", transform=axes[0].get_xaxis_transform(),
                     color=TEXT_GREY, fontsize=8, va="bottom")
    notes = "\n".join(f"{number}  {text}" for number, (_, text) in enumerate(event_x, start=1))
    fig.text(0.07, 0.005, notes, color=TEXT_GREY, fontsize=8, va="bottom")

    fig.tight_layout(rect=(0, 0.02 + 0.012 * len(event_x), 1, 1))
    fig.savefig(path, dpi=110)
    plt.close(fig)


def main():
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    link = PlantLink()
    if not link.connect():
        raise SystemExit("Cannot reach the PLC or the twin. Is `docker compose up -d` running?")

    # `python -m plc.demo_stage2 estop` runs only part 2
    if "estop" not in sys.argv[1:]:
        print("Part 1: normal start, run and stop", flush=True)
        day = normal_day(link)
        day.table().to_csv(RESULTS_DIR / "normal_day.csv", index=False)
        plot_run(day, RESULTS_DIR / "plc_normal_day.png",
                 "PLC runs the twin: start, production, stop (simulated)", x_in_minutes=True)

    print("Part 2: emergency stop", flush=True)
    estop = emergency_stop(link)
    estop.table().to_csv(RESULTS_DIR / "emergency_stop.csv", index=False)
    plot_run(estop, RESULTS_DIR / "plc_emergency_stop.png",
             "Emergency stop while running (simulated)", x_in_minutes=False)
    link.close()
    print(f"Written to {RESULTS_DIR}")


if __name__ == "__main__":
    main()
