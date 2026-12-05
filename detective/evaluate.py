"""Stage 5: train the detector on healthy runs, test it on other seeds.

Seeds are split by number, so training and test never share a run:
    healthy runs, seeds 101..199   training (the only data the detector learns from)
    healthy runs, seeds 201..299   test: false alarms
    fault runs,   seeds 301..399   test: warning time before the PLC trip

For every fault run: when the first warning came, how many minutes before the
PLC trip, which signal gave the first clue, and when each method (physics
residuals, anomaly model) fired on its own. A warning before the simulated
fault started counts as a false alarm.

    python -m detective.evaluate

Writes results/stage5/detection.json and the plots in results/stage5/.
"""

import json

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import pandas as pd

from detective.anomaly import WINDOW_STEP_S
from detective.detector import detect, first_by_method, first_warning, fit
from detective.runs import INDEX_FILE, RUNS_DIR
from plc.demo_stage2 import GRID_GREY, LIMIT_GREY, SERIES_COLOURS, TEXT_GREY, style_axis

RESULTS_DIR = RUNS_DIR.parent
TRAIN_SEEDS = range(101, 200)
TEST_HEALTHY_SEEDS = range(201, 300)
TEST_FAULT_SEEDS = range(301, 400)


def load_runs():
    index = json.loads(INDEX_FILE.read_text(encoding="utf-8"))
    runs = []
    for file_name, summary in index.items():
        runs.append((summary, pd.read_csv(RUNS_DIR / file_name)))
    return runs


def operating_hours(run):
    """Simulated hours with the fan commanded on (the time the detector is watching)."""
    on = run["Fan/RunCommand"].astype(bool)
    return float(run["sim_time_s"].diff().where(on).sum() / 3600.0)


def evaluate_healthy(runs, model):
    rows = []
    for summary, run in runs:
        result = detect(run, model)
        rows.append({"seed": summary["seed"], "operating_hours": round(operating_hours(run), 2),
                     "false_alarms": len(result["episodes"]),
                     "first_clues": [clue for _, _, clue in result["clues"]][:3]})
    return rows


def evaluate_faults(runs, model, out_dir=RESULTS_DIR):
    rows = []
    for summary, run in runs:
        result = detect(run, model)
        fault_start_s = summary["fault_start_s"]
        trip_s = summary.get("trip_s")
        early = [episode for episode in result["episodes"] if episode[1] < fault_start_s]
        first = first_warning(result, after_s=fault_start_s)
        row = {"fault": summary["name"], "seed": summary["seed"], "plc_trip_cause": summary.get("plc_trip_cause"),
               "minutes_fault_start_to_trip": summary.get("minutes_from_fault_start_to_trip"),
               "false_alarms_before_fault": len(early)}
        if first and trip_s and first[0] <= trip_s:
            row.update({"warned": True, "minutes_warning_before_trip": round((trip_s - first[0]) / 60.0, 1),
                        "minutes_fault_start_to_warning": round((first[0] - fault_start_s) / 60.0, 1),
                        "first_clue": first[2], "first_method": first[1]})
        else:
            row.update({"warned": False})
        for method in ("physics residual", "anomaly model"):
            found = first_by_method(result, method, after_s=fault_start_s)
            key = "residuals" if method == "physics residual" else "anomaly_model"
            if found and trip_s and found[0] <= trip_s:
                row[f"{key}_minutes_before_trip"] = round((trip_s - found[0]) / 60.0, 1)
                row[f"{key}_clue"] = found[2]
            else:
                row[f"{key}_minutes_before_trip"] = None
        rows.append(row)
        plot_fault_run(summary, run, result, row, model, out_dir)
    return rows


# --------------------------------------------------------------------------
# Plot: the clue signal, the warning and the trip, for one fault run
# --------------------------------------------------------------------------

CLUE_SIGNALS = {
    "thermocouple_failure": ("Thermocouples (C)", ["HeatingZone/T1", "HeatingZone/T2", "HeatingZone/T3"]),
    "thermocouple_drift": ("Thermocouples (C)", ["HeatingZone/T1", "HeatingZone/T2", "HeatingZone/T3"]),
    "bearing_wear": ("Fan current (A)", ["Fan/MotorCurrent"]),
    "contactor_chatter": ("Fan speed (rpm)", ["Fan/SpeedFeedback"]),
    "sticky_damper": ("Damper (%)", ["ExhaustDamper/Command", "ExhaustDamper/Position"]),
    "chain_desync": ("Chain speed (m/min)", ["ChainConveyor/LeftSpeed", "ChainConveyor/RightSpeed"]),
    "burner_valve_stuck": ("Burner firing (%)", ["HeatingZone/BurnerFiringCommand", "HeatingZone/BurnerFiringFeedback"]),
}
CLUE_RESIDUALS = {
    "thermocouple_failure": "T3 jumpiness",
    "thermocouple_drift": "T3 vs other thermocouples",
    "bearing_wear": "fan current vs fan law",
    "contactor_chatter": "fan speed dips",
    "sticky_damper": "damper position vs actuator model",
    "chain_desync": "chain follower vs master",
    "burner_valve_stuck": "burner firing vs command",
}

FAULT_PARTS = {
    "thermocouple_failure": "heating zone",
    "thermocouple_drift": "heating zone",
    "bearing_wear": "fan",
    "contactor_chatter": "fan",
    "sticky_damper": "damper",
    "chain_desync": "chain",
    "burner_valve_stuck": "heating zone",
}


def plot_fault_run(summary, run, result, row, model, out_dir=RESULTS_DIR):
    fault = summary["name"]
    x0 = summary["fault_start_s"]
    fig, axes = plt.subplots(3, 1, figsize=(11, 8), sharex=True, gridspec_kw={"height_ratios": [1.2, 1, 0.7]})
    minutes = (run["sim_time_s"] - x0) / 60.0

    ylabel, columns = CLUE_SIGNALS[fault]
    for i, column in enumerate(columns):
        values = run[column].clip(upper=250) if "HeatingZone" in column else run[column]
        axes[0].plot(minutes, values, color=SERIES_COLOURS[i], linewidth=1.0, label=column.split("/")[-1])
    if len(columns) > 1:
        axes[0].legend(loc="best", frameon=False, ncol=len(columns))
    style_axis(axes[0], ylabel)
    fig.suptitle(f"Fault Detective on a simulated {fault.replace('_', ' ')} (seed {summary['seed']})", x=0.06,
                 ha="left")

    name = CLUE_RESIDUALS[fault]
    residual = result["residuals"][name]
    low, high = model["residual"]["bands"][name]
    axes[1].plot((residual.index - x0) / 60.0, residual, color=SERIES_COLOURS[0], linewidth=1.0)
    for i, limit in enumerate((low, high)):
        axes[1].axhline(limit, color=LIMIT_GREY, linestyle="--", linewidth=1.0,
                        label="healthy band (from training runs)" if i == 0 else None)
    axes[1].legend(loc="best", frameon=False, fontsize=8)
    style_axis(axes[1], "Residual:\n" + name.replace(" vs ", "\nvs "))

    scores = result["scores"]
    if len(scores):
        # The forest of the part this fault belongs to: below 0 = unlike any healthy window
        part = FAULT_PARTS[fault]
        margin = scores[f"{part} margin"].astype(float)
        # Break the line where no window was judged (not steady), instead of drawing across the gap
        gap = pd.Series(margin.index, index=margin.index).diff() > 2 * WINDOW_STEP_S
        margin = pd.concat([margin, pd.Series(float("nan"), index=margin.index[gap] - 1.0)]).sort_index()
        axes[2].plot((margin.index - x0) / 60.0, margin, color=SERIES_COLOURS[0], linewidth=1.0)
        axes[2].axhline(0.0, color=LIMIT_GREY, linestyle="--", linewidth=1.0)
    style_axis(axes[2], f"Anomaly score, {FAULT_PARTS[fault]}\n(minus threshold)")
    axes[2].set_xlabel("Simulated minutes since the fault started", color=TEXT_GREY)

    marks = [(0.0, "fault starts")]
    if row.get("warned"):
        marks.append((row["minutes_fault_start_to_warning"], "first warning"))
    if summary.get("trip_s"):
        marks.append(((summary["trip_s"] - x0) / 60.0, "PLC trip"))
    for ax in axes:
        for mark_x, _ in marks:
            ax.axvline(mark_x, color=GRID_GREY, linewidth=1.4, zorder=0)
    # Labels above the top plot, one row each, so they never cover the data or each other
    for i, (mark_x, text) in enumerate(marks):
        axes[0].text(mark_x, 1.02 + 0.09 * i, f" {text}", transform=axes[0].get_xaxis_transform(), color=TEXT_GREY,
                     fontsize=8, va="bottom")
    fig.tight_layout()
    fig.savefig(out_dir / f"detect_{fault}_seed{summary['seed']}.png", dpi=110)
    plt.close(fig)


def main():
    runs = load_runs()
    train = [run for summary, run in runs if summary["kind"] == "healthy" and summary["seed"] in TRAIN_SEEDS]
    test_healthy = [(s, r) for s, r in runs if s["kind"] == "healthy" and s["seed"] in TEST_HEALTHY_SEEDS]
    test_faults = [(s, r) for s, r in runs if s["kind"] == "fault" and s["seed"] in TEST_FAULT_SEEDS]
    print(f"training on {len(train)} healthy runs; testing on {len(test_healthy)} healthy and "
          f"{len(test_faults)} fault runs (other seeds)")

    model = fit(train)
    train_check = evaluate_healthy([(s, r) for s, r in runs if s["kind"] == "healthy" and s["seed"] in TRAIN_SEEDS],
                                   model)
    healthy = evaluate_healthy(test_healthy, model)
    faults = evaluate_faults(test_faults, model)

    hours = sum(row["operating_hours"] for row in healthy)
    alarms = sum(row["false_alarms"] for row in healthy)
    report = {
        "training_runs": len(train),
        "fan_law": {"a0": model["residual"]["fan_current_a0"], "a1": model["residual"]["fan_current_a1"]},
        "damper_rate_pct_per_s": model["residual"]["damper_rate_pct_per_s"],
        "bands": model["residual"]["bands"],
        "anomaly_training_windows": model["anomaly"]["training_windows"],
        "healthy_training_runs": train_check,
        "healthy_test_runs": healthy,
        "healthy_test_summary": {"runs": len(healthy), "operating_hours": round(hours, 1),
                                 "false_alarm_episodes": alarms,
                                 "runs_with_a_false_alarm": sum(1 for row in healthy if row["false_alarms"])},
        "fault_runs": faults,
    }
    (RESULTS_DIR / "detection.json").write_text(json.dumps(report, indent=2), encoding="utf-8")

    print(f"\nhealthy test runs: {alarms} false alarm episodes in {hours:.1f} operating hours "
          f"({report['healthy_test_summary']['runs_with_a_false_alarm']} of {len(healthy)} runs)")
    print("\nfault runs:")
    for row in faults:
        if row["warned"]:
            print(f"  {row['fault']:22s} seed {row['seed']}: warning {row['minutes_warning_before_trip']:5.1f} min "
                  f"before the trip ({row['plc_trip_cause']}), first clue: {row['first_clue']} ({row['first_method']})")
        else:
            print(f"  {row['fault']:22s} seed {row['seed']}: no warning before the trip ({row['plc_trip_cause']})")


if __name__ == "__main__":
    main()
