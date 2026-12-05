"""Stage 6: the full Fault Detective (with the heat balance and burner residuals)
on the recorded runs, and how good its diagnosis is.

Same seed split as Stage 5: trained on healthy runs 101..199 only, tested on
healthy runs 201..299 (false alarms) and fault runs 301..399. For each fault run,
at the moment of the first warning:
    - is the faulty component ranked first? among the top 3?
    - the estimated time to the PLC trip against the real time it took
    - the warning code and safe action the advice would carry
and the fault report written at that moment.

    python -m detective.evaluate_diagnosis

Writes results/stage6/diagnosis.json, the plots and one example report per fault.
"""

import json

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt

from detective.detector import detect, first_warning
from detective.diagnosis import advise
from detective.evaluate import TEST_FAULT_SEEDS, TEST_HEALTHY_SEEDS, TRAIN_SEEDS, evaluate_faults, \
    evaluate_healthy, load_runs
from detective.advisor import RESULTS_DIR, load_or_fit_model
from detective.report import fault_report
from detective.residuals import TCS, heat_balance_prediction
from plc.demo_stage2 import GRID_GREY, LIMIT_GREY, SERIES_COLOURS, TEXT_GREY, style_axis

TRUE_COMPONENT = {"thermocouple_failure": 3, "thermocouple_drift": 3, "bearing_wear": 4, "contactor_chatter": 5,
                  "sticky_damper": 6, "chain_desync": 7, "burner_valve_stuck": 8}
EXAMPLES_DIR = RESULTS_DIR / "example_reports"
LATER_S = 180.0      # second look: 3 minutes after the first warning


TEMPERATURE_FAULTS = ("thermocouple_failure", "thermocouple_drift", "burner_valve_stuck")


def heat_balance_summary(result, model, summary):
    """Per thermocouple: when its heat balance residual first left the band (minutes after
    the fault started, None = never before the trip) and its mean over the last 30 s before the trip."""
    flags = result["flags"]
    residuals = result["residuals"]
    trip_s = summary["trip_s"]
    out = {}
    for n in (1, 2, 3):
        name = f"T{n} vs heat balance"
        flagged = flags[name][(flags.index >= summary["fault_start_s"]) & (flags.index <= trip_s)]
        first_s = flagged[flagged].index.min() if flagged.any() else None
        before_trip = residuals[name][(residuals.index > trip_s - 30) & (residuals.index <= trip_s)]
        out[f"T{n}"] = {"minutes_after_fault_start_out_of_band": None if first_s is None
                        else round((first_s - summary["fault_start_s"]) / 60.0, 1),
                        "mean_c_last_30s_before_trip": round(float(before_trip.mean()), 1)}
    return out


def diagnose_fault_runs(runs, model):
    rows = []
    for summary, run in runs:
        result = detect(run, model)
        first = first_warning(result, after_s=summary["fault_start_s"])
        trip_s = summary.get("trip_s")
        row = {"fault": summary["name"], "seed": summary["seed"], "plc_trip_cause": summary.get("plc_trip_cause")}
        if not first or not trip_s or first[0] > trip_s:
            row["warned"] = False
            rows.append(row)
            continue
        at_s = first[0]
        advice = advise(run, result, model, at_s)
        codes = [entry["code"] for entry in advice["ranking"]]
        truth = TRUE_COMPONENT[summary["name"]]
        estimate = advice["time_to_trip"]["minutes"]
        row.update({
            "warned": True,
            "ranking": [entry["component"] for entry in advice["ranking"]],
            "scores": [entry["score"] for entry in advice["ranking"]],
            "top1_correct": codes[0] == truth,
            "top3_correct": truth in codes,
            "actual_minutes_to_trip": round((trip_s - at_s) / 60.0, 1),
            "estimated_minutes_to_trip": None if estimate is None else round(estimate, 1),
            "time_to_trip_basis": advice["time_to_trip"]["basis"],
            "warning_code": advice["warning_code"],
            "safe_action": advice["safe_action"],
        })
        # The advisor keeps estimating every 10 s; a trend needs a few minutes of the fault behind it
        later_s = at_s + LATER_S
        if later_s < trip_s:
            later = advise(run, result, model, later_s)
            estimate = later["time_to_trip"]["minutes"]
            row.update({"later_top1_correct": later["ranking"][0]["code"] == truth,
                        "later_actual_minutes_to_trip": round((trip_s - later_s) / 60.0, 1),
                        "later_estimated_minutes_to_trip": None if estimate is None else round(estimate, 1),
                        "later_warning_code": later["warning_code"]})
        if summary["name"] in TEMPERATURE_FAULTS:
            row["heat_balance"] = heat_balance_summary(result, model, summary)
        rows.append(row)
        if summary["seed"] == min(TEST_FAULT_SEEDS):
            what = {"machine_state": run.loc[run["sim_time_s"] <= at_s, "Machine/StateName"].iloc[-1],
                    "first_method": first[1], "first_clue": first[2],
                    "run_name": f"recorded run, simulated {summary['name'].replace('_', ' ')}, seed {summary['seed']}"}
            events = [(at_s, "advisory alarm raised (low priority); waiting for the operator"),
                      (trip_s, f"PLC tripped: {summary.get('plc_trip_cause')} (this recorded run had no advisor "
                               f"in the loop; see results/stage6/trials for runs with one)")]
            EXAMPLES_DIR.mkdir(parents=True, exist_ok=True)
            (EXAMPLES_DIR / f"{summary['name']}_seed{summary['seed']}.md").write_text(
                fault_report(advice, what, events, at_s), encoding="utf-8")
    return rows


def plot_heat_balance(runs, model, seed):
    """The question of Stage 6: a sensor that is wrong, or a zone that is really hot?
    Left a drifting T3, right a stuck burner valve: the thermocouples against the
    zone temperature that the heat balance explains."""
    cases = [("thermocouple_drift", "Thermocouple T3 drifts"), ("burner_valve_stuck", "Burner gas valve stuck open")]
    fig, axes = plt.subplots(1, 2, figsize=(12, 4.6), sharey=True)
    for ax, (fault, title) in zip(axes, cases):
        summary, run = next((s, r) for s, r in runs if s["name"] == fault and s["seed"] == seed)
        x0 = summary["fault_start_s"]
        for i, tc in enumerate(TCS):
            ax.plot((run["sim_time_s"] - x0) / 60.0, run[tc].rolling(10, min_periods=1).mean(),
                    color=SERIES_COLOURS[i], linewidth=1.0, label=tc.split("/")[-1])
        predicted = heat_balance_prediction(run, model["residual"]["heat_balance"])
        ax.plot((predicted.index - x0) / 60.0, predicted, color=TEXT_GREY, linewidth=2.0, linestyle="--",
                label="heat balance (burner, fan, losses)")
        ax.axhline(210.0, color=LIMIT_GREY, linestyle=":", linewidth=1.0)
        ax.text(ax.get_xlim()[0], 211.0, " over-temperature trip 210 C", color=TEXT_GREY, fontsize=8, va="bottom")
        ax.axvline(0.0, color=GRID_GREY, linewidth=1.4, zorder=0)
        ax.axvline((summary["trip_s"] - x0) / 60.0, color=GRID_GREY, linewidth=1.4, zorder=0)
        ax.set_title(title, loc="left", fontsize=10, color=TEXT_GREY)
        style_axis(ax, "Temperature (C)" if ax is axes[0] else "")
        ax.set_xlabel("Simulated minutes since the fault started (lines: fault, PLC trip)", color=TEXT_GREY)
        ax.set_ylim(150, 225)
    axes[0].legend(loc="lower left", frameon=False, fontsize=8)
    fig.suptitle(f"Sensor wrong, or zone really hot? (seed {seed})", x=0.06, ha="left")
    fig.tight_layout()
    fig.savefig(RESULTS_DIR / "heat_balance_drift_vs_stuck_valve.png", dpi=110)
    plt.close(fig)


def main():
    runs = load_runs()
    train = [run for summary, run in runs if summary["kind"] == "healthy" and summary["seed"] in TRAIN_SEEDS]
    test_healthy = [(s, r) for s, r in runs if s["kind"] == "healthy" and s["seed"] in TEST_HEALTHY_SEEDS]
    test_faults = [(s, r) for s, r in runs if s["kind"] == "fault" and s["seed"] in TEST_FAULT_SEEDS]
    print(f"training on {len(train)} healthy runs; testing on {len(test_healthy)} healthy and "
          f"{len(test_faults)} fault runs", flush=True)

    model = load_or_fit_model(train)
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    train_check = evaluate_healthy([(s, r) for s, r in runs if s["kind"] == "healthy" and s["seed"] in TRAIN_SEEDS],
                                   model)
    healthy = evaluate_healthy(test_healthy, model)
    detection = evaluate_faults(test_faults, model, RESULTS_DIR)
    diagnosis = diagnose_fault_runs(test_faults, model)

    warned = [row for row in diagnosis if row["warned"]]
    hours = sum(row["operating_hours"] for row in healthy)
    report = {
        "training_runs": len(train),
        "heat_balance": model["residual"]["heat_balance"],
        "burner_lag_s": model["residual"]["burner_lag_s"],
        "bands": model["residual"]["bands"],
        "healthy_training_runs": train_check,
        "healthy_test_runs": healthy,
        "healthy_test_summary": {"runs": len(healthy), "operating_hours": round(hours, 1),
                                 "false_alarm_episodes": sum(row["false_alarms"] for row in healthy),
                                 "runs_with_a_false_alarm": sum(1 for row in healthy if row["false_alarms"])},
        "fault_runs": detection,
        "diagnosis": diagnosis,
        "diagnosis_summary": {"fault_runs": len(diagnosis), "warned": len(warned),
                              "top1_correct": sum(row["top1_correct"] for row in warned),
                              "top3_correct": sum(row["top3_correct"] for row in warned)},
    }
    (RESULTS_DIR / "diagnosis.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    plot_heat_balance(test_faults, model, min(TEST_FAULT_SEEDS))

    print(f"\nhealthy test runs: {report['healthy_test_summary']}")
    print(f"training runs with a warning: {sum(1 for row in train_check if row['false_alarms'])}")
    print(f"\ndiagnosis at the first warning: {report['diagnosis_summary']}")
    for row in diagnosis:
        if not row["warned"]:
            print(f"  {row['fault']:22s} {row['seed']}: no warning before the trip")
            continue
        print(f"  {row['fault']:22s} {row['seed']}: top {row['ranking'][0]:24s} ok1={row['top1_correct']!s:5s} "
              f"ok3={row['top3_correct']!s:5s} trip in {row['actual_minutes_to_trip']:5.1f} min, "
              f"estimated {row['estimated_minutes_to_trip']} | code {row['warning_code']} action {row['safe_action']}"
              f" | +3 min: trip in {row.get('later_actual_minutes_to_trip')}, estimated "
              f"{row.get('later_estimated_minutes_to_trip')}, top ok {row.get('later_top1_correct')}")
    for row in detection:
        print(f"  detection {row['fault']:22s} {row['seed']}: warned={row['warned']} "
              f"{row.get('minutes_warning_before_trip')} min before, clue {row.get('first_clue')}")


if __name__ == "__main__":
    main()
