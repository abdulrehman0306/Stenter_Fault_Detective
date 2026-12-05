"""Stage 3: the reactive baseline. Each simulated fault, with only the PLC watching.

For every fault this starts a fresh stack (cold twin, PLC in STOPPED), runs the
machine the way an operator would, injects the fault, and records when and why
the PLC trips. There is no Fault Detective yet: this is how the machine behaves
today, and the time later stages have to beat.

The twin runs in real time (speed factor 1). The PLC's timers and its PI
controller always run in real time, so a faster twin would make every PLC
delay look 10 times longer to the machine and give wrong trip times.
All six faults take about two hours.

    python -m plc.reactive_baseline                       all six faults
    python -m plc.reactive_baseline sticky_damper         only the named ones
    python -m plc.reactive_baseline --plot-only           redraw from the saved results

Writes results/stage3/<fault>.csv, reactive_<fault>.png and reactive_baseline.json.
"""

import json
import sys
import time
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import pandas as pd

import settings
from plc import stack
from plc.demo_stage2 import GRID_GREY, LIMIT_GREY, SERIES_COLOURS, TEXT_GREY, style_axis
from plc.link import STATE_NAMES, TRIP_NAMES
from twin.faults import FAULT_NAMES

RESULTS_DIR = Path(__file__).resolve().parent.parent / "results" / "stage3"
SUMMARY_FILE = RESULTS_DIR / "reactive_baseline.json"

SEVERITY = 1.0
SAMPLE_PERIOD_S = 0.2              # fast enough to catch short burnout readings and drop-outs
PRODUCTION_BEFORE_FAULT_S = 120.0  # the machine runs normally for a while before the fault starts
MAX_WAIT_FOR_TRIP_S = 3600.0
RECORD_AFTER_TRIP_S = 30.0
WARM_START_ZONE_C = 176.0

RATED_A = settings.FAN_MOTOR_RATED_CURRENT_A

# How each fault is run:
#   warm_start   the zone is set warm before the start, so the run does not repeat the heat-up
#   inject       "power_on": the fault is there from the start (it only shows once the sensor is warm)
#                "starting": while heating up, after the damper has reached its heat-up position
#                "running":  after some normal production
#   true_cause   what is really wrong (the PLC cannot know this)
SCENARIOS = {
    "thermocouple_failure": dict(warm_start=False, inject="power_on",
                                 true_cause="bad contact in the hot junction of thermocouple T3"),
    "thermocouple_drift": dict(warm_start=True, inject="running",
                               true_cause="thermocouple T3 reads too high (drift)"),
    "bearing_wear": dict(warm_start=True, inject="running",
                         true_cause="fan motor bearing worn, then seized"),
    "contactor_chatter": dict(warm_start=True, inject="running",
                              true_cause="line contactor of the fan VFD chattering"),
    "sticky_damper": dict(warm_start=True, inject="starting",
                          true_cause="exhaust damper linkage sticking"),
    "chain_desync": dict(warm_start=True, inject="running",
                         true_cause="follower chain drive slipping behind the master"),
}


class BaselineRecorder:
    """Samples the PLC status and the twin, and notes the events of the run."""

    def __init__(self, link):
        self.link = link
        self.rows = []
        self.events = []

    def sample(self):
        status = self.link.plc_status()
        twin = self.link.twin_readings()
        # The damper command is what the PLC wrote into the twin (holding register 3).
        damper_cmd_raw = self.link.twin.read_holding_registers(
            3, count=1, device_id=settings.TWIN_MODBUS_DEVICE_ID).registers[0]
        row = {"sim_time_s": twin["sim_time_s"], "damper_cmd_pct": damper_cmd_raw / 10.0,
               "active_faults": " ".join(twin["active_faults"])}
        row.update({key: status[key] for key in ("state", "state_name", "trip_code", "trip_name",
                                                 "zone_temp_c", "burner_output_pct", "warning_bits",
                                                 "interlock_bits", "fan_run_cmd", "burner_enable",
                                                 "chain_run_cmd")})
        row.update({key: twin[key] for key in ("zone_t1_c", "zone_t2_c", "zone_t3_c", "fan_speed_fb_rpm",
                                               "fan_current_a", "fan_winding_temp_c", "burner_firing_fb_pct",
                                               "chain_left_m_per_min", "chain_right_m_per_min",
                                               "damper_pos_pct", "fan_running_fb")})
        self.rows.append(row)
        return row

    def note(self, text):
        sim_time_s = self.link.twin_readings()["sim_time_s"]
        self.events.append((sim_time_s, text))
        print(f"  sim {sim_time_s / 60:6.1f} min  {text}", flush=True)
        return sim_time_s

    def record_until(self, condition, timeout_s):
        """Sample until condition(row) is true. Output: True if it happened in time."""
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            if condition(self.sample()):
                return True
            time.sleep(SAMPLE_PERIOD_S)
        return False

    def record_for(self, seconds):
        self.record_until(lambda row: False, seconds)


def run_scenario(fault):
    """Run one fault with only the PLC watching. Output: (recorder, summary dict)."""
    scenario = SCENARIOS[fault]
    print(f"\n{fault}: starting a fresh stack (cold twin, real time)", flush=True)
    result = stack.compose("up", "-d", "--build", "--force-recreate", speed_factor=1)
    if result.returncode != 0:
        raise SystemExit(result.stderr)
    link = stack.wait_until_ready(120)
    if link is None:
        raise SystemExit("PLC did not come up with a healthy link to the twin")

    rec = BaselineRecorder(link)
    rec.record_for(2)
    if scenario["warm_start"]:
        link.set_zone_temp(WARM_START_ZONE_C)
    if scenario["inject"] == "power_on":
        fault_start_s = link.twin_readings()["sim_time_s"]
        link.inject_fault(fault, fault_start_s, SEVERITY)
        rec.note(f"simulated fault present from power on: {fault}")

    link.command("reset")
    rec.record_until(lambda r: r["state_name"] == "IDLE", 5)
    start_s = rec.note("operator presses start" + (" (warm start)" if scenario["warm_start"] else " (cold machine)"))
    link.command("start")

    if scenario["inject"] == "starting":
        # Wait until the damper has reached its heat-up position, so the fault
        # shows at the next damper move (to the production position).
        rec.record_until(lambda r: r["damper_pos_pct"] >= settings.RUN_HEATUP_DAMPER_PCT - 1.0, 120)
        rec.record_for(30)
        fault_start_s = rec.note(f"simulated fault starts: {fault}")
        link.inject_fault(fault, fault_start_s, SEVERITY)
    elif scenario["inject"] == "running":
        rec.record_until(lambda r: r["state_name"] in ("RUNNING", "FAULT"), 3600)
        if rec.rows[-1]["state_name"] != "RUNNING":
            raise SystemExit(f"{fault}: machine did not reach RUNNING")
        rec.note("PLC: zone at temperature, chain started (RUNNING)")
        rec.record_for(PRODUCTION_BEFORE_FAULT_S)
        fault_start_s = rec.note(f"simulated fault starts: {fault}")
        link.inject_fault(fault, fault_start_s, SEVERITY)

    tripped = rec.record_until(lambda r: r["state_name"] == "FAULT", MAX_WAIT_FOR_TRIP_S)
    summary = {"fault": fault, "severity": SEVERITY, "true_cause": scenario["true_cause"],
               "warm_start": scenario["warm_start"], "start_s": start_s, "fault_start_s": fault_start_s,
               "tripped": tripped}
    if tripped:
        trip_row = rec.rows[-1]
        states_before = [row["state_name"] for row in rec.rows if row["state_name"] != "FAULT"]
        warnings_before = any(row["warning_bits"] != 0 for row in rec.rows[:-1])
        trip_s = rec.note(f"PLC trips: {trip_row['trip_name']}")
        summary.update({
            "trip_s": trip_s,
            "trip_code": trip_row["trip_code"],
            "plc_trip_cause": TRIP_NAMES.get(trip_row["trip_code"], str(trip_row["trip_code"])),
            "state_before_trip": states_before[-1],
            "minutes_from_start_to_trip": round((trip_s - start_s) / 60.0, 1),
            "minutes_from_fault_start_to_trip": round((trip_s - fault_start_s) / 60.0, 1),
            "plc_warning_before_trip": warnings_before,
        })
        rec.record_for(RECORD_AFTER_TRIP_S)
    else:
        rec.note("no trip within the time limit")

    summary["events"] = rec.events
    link.close()
    return rec, summary


# --------------------------------------------------------------------------
# Plots
# --------------------------------------------------------------------------

TEMPERATURES = ("Zone temperature (C)", [("zone_t1_c", "T1"), ("zone_t2_c", "T2"), ("zone_t3_c", "T3")],
                [(settings.ZONE_OVERTEMP_TRIP_C, "over-temperature trip")])

# For each fault: the panels to draw below the PLC state: (y label, [(column, label)], [(limit, label)])
PLOT_PANELS = {
    "thermocouple_failure": [TEMPERATURES,
                             ("Burner firing (%)", [("burner_firing_fb_pct", "burner firing")], [])],
    "thermocouple_drift": [TEMPERATURES,
                           ("Burner firing (%)", [("burner_firing_fb_pct", "burner firing")], [])],
    "bearing_wear": [("Fan current (A)", [("fan_current_a", "fan current")],
                      [(RATED_A * settings.FAN_CURRENT_WARNING_PCT / 100, "110 % warning"),
                       (RATED_A * settings.FAN_CURRENT_TRIP_PCT / 100, "125 % trip")]),
                     ("Winding temperature (C)", [("fan_winding_temp_c", "winding")], [])],
    "contactor_chatter": [("Fan run feedback", [("fan_running_fb", "VFD running")], []),
                          ("Fan speed (rpm)", [("fan_speed_fb_rpm", "fan speed")], [])],
    "sticky_damper": [("Damper (%)", [("damper_cmd_pct", "command"), ("damper_pos_pct", "position")], []),
                      ("Damper error (%)", [("damper_error_pct", "command minus position")],
                       [(settings.DAMPER_ERROR_TRIP_PCT, "trip after 90 s")])],
    "chain_desync": [("Chain speed (m/min)", [("chain_left_m_per_min", "left (master)"),
                                              ("chain_right_m_per_min", "right (follower)")], []),
                     ("Left minus right (m/min)", [("chain_gap_m_per_min", "difference")],
                      [(settings.CHAIN_MISMATCH_TRIP_M_PER_MIN, "trip after 3 s")])],
}
TEMPERATURE_PLOT_TOP_C = 250.0     # burnout readings (400 C) are cut off and labelled instead


def plot_scenario(run, summary, path):
    run = run.copy()
    run["damper_error_pct"] = run["damper_cmd_pct"] - run["damper_pos_pct"]
    run["chain_gap_m_per_min"] = run["chain_left_m_per_min"] - run["chain_right_m_per_min"]
    run["fan_running_fb"] = run["fan_running_fb"].astype(float)
    start_s = summary["start_s"]
    x = (run["sim_time_s"] - start_s) / 60.0

    panels = PLOT_PANELS[summary["fault"]]
    fig, axes = plt.subplots(1 + len(panels), 1, figsize=(11, 3.0 + 2.6 * len(panels)), sharex=True,
                             gridspec_kw={"height_ratios": [0.7] + [1.0] * len(panels)})

    ax = axes[0]
    state_order = [2, 4, 3, 6, 11, 7, 9]
    level = run["state"].map({s: i for i, s in enumerate(state_order)})
    ax.step(x, level, where="post", color=SERIES_COLOURS[0], linewidth=1.5)
    ax.set_yticks(range(len(state_order)), [STATE_NAMES[s] for s in state_order])
    style_axis(ax, "PLC state")
    ax.set_title(f"Reactive baseline: {summary['fault'].replace('_', ' ')} (simulated fault, PLC only)",
                 loc="left")

    for ax, (ylabel, series, limits) in zip(axes[1:], panels):
        for i, (column, label) in enumerate(series):
            values = run[column]
            if ylabel == TEMPERATURES[0]:
                values = values.clip(upper=TEMPERATURE_PLOT_TOP_C)
            ax.plot(x, values, color=SERIES_COLOURS[i], linewidth=1.1, label=label)
        for limit, label in limits:
            ax.axhline(limit, color=LIMIT_GREY, linestyle="--", linewidth=1.0)
            ax.text(x.iloc[0], limit, f" {label}", color=LIMIT_GREY, fontsize=8, va="bottom")
        if ylabel == TEMPERATURES[0]:
            ax.set_ylim(top=TEMPERATURE_PLOT_TOP_C + 10)
            burnout = run[run["zone_t3_c"] >= settings.TC_BURNOUT_READING_C - 1]
            if len(burnout):
                first_x = (burnout["sim_time_s"].iloc[0] - start_s) / 60.0
                ax.annotate("T3 reads 400 C\n(open circuit)", xy=(first_x, TEMPERATURE_PLOT_TOP_C),
                            xytext=(-10, -28), textcoords="offset points", ha="right",
                            color=TEXT_GREY, fontsize=8)
        if len(series) > 1:
            # "best": matplotlib puts the legend where it covers the fewest data points.
            ax.legend(loc="best", frameon=False, ncol=len(series))
        style_axis(ax, ylabel)
    axes[-1].set_xlabel("Simulated time since start (min)", color=TEXT_GREY)

    # Fault start and trip as vertical lines
    marks = [((summary["fault_start_s"] - start_s) / 60.0, "fault starts")]
    if summary["tripped"]:
        marks.append(((summary["trip_s"] - start_s) / 60.0, "PLC trip: " + summary["plc_trip_cause"]))
    for ax in axes:
        for mark_x, _ in marks:
            ax.axvline(mark_x, color=GRID_GREY, linewidth=1.4, zorder=0)
    for mark_x, text in marks:
        axes[0].text(mark_x, 0.55, f" {text}", transform=axes[0].get_xaxis_transform(),
                     color=TEXT_GREY, fontsize=8, va="center",
                     bbox=dict(facecolor="white", edgecolor="none", pad=1.0))

    fig.tight_layout()
    fig.savefig(path, dpi=110)
    plt.close(fig)


def load_summaries():
    if SUMMARY_FILE.exists():
        return json.loads(SUMMARY_FILE.read_text(encoding="utf-8"))
    return {}


def main():
    args = sys.argv[1:]
    plot_only = "--plot-only" in args
    # The six Stage 3 faults. The burner valve fault came in Stage 6 and is run
    # with detective.runs (whole machine at 10x).
    faults = [name for name in args if not name.startswith("--")] or list(SCENARIOS)
    unknown = [name for name in faults if name not in SCENARIOS]
    if unknown:
        raise SystemExit(f"unknown fault(s): {unknown}; known: {list(SCENARIOS)}")
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    summaries = load_summaries()

    for fault in faults:
        csv_path = RESULTS_DIR / f"{fault}.csv"
        if plot_only:
            run = pd.read_csv(csv_path)
        else:
            rec, summary = run_scenario(fault)
            run = pd.DataFrame(rec.rows)
            run.to_csv(csv_path, index=False)
            summaries[fault] = summary
            SUMMARY_FILE.write_text(json.dumps(summaries, indent=2), encoding="utf-8")
        plot_scenario(run, summaries[fault], RESULTS_DIR / f"reactive_{fault}.png")

    if not plot_only:
        stack.compose("stop", speed_factor=1)

    print("\nReactive baseline (simulated faults, PLC only):")
    for fault in FAULT_NAMES:
        if fault not in summaries:
            continue
        s = summaries[fault]
        if s["tripped"]:
            print(f"  {fault:22s} trip '{s['plc_trip_cause']}' in {s['state_before_trip']}, "
                  f"{s['minutes_from_fault_start_to_trip']} min after the fault started, "
                  f"PLC warning before: {'yes' if s['plc_warning_before_trip'] else 'no'}")
        else:
            print(f"  {fault:22s} no trip")
    print(f"Written to {RESULTS_DIR}")


if __name__ == "__main__":
    main()
