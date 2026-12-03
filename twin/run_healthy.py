"""Run the healthy machine section on its own with a simulated clock.

Usage:  python -m twin.run_healthy
Writes results/stage1/healthy_run.csv and the plots in results/stage1/.

The clock is simulated: 100 minutes of machine time take a few seconds,
because each step just adds TIME_STEP_S to the time instead of waiting.
"""

from pathlib import Path

import pandas as pd

import settings
from twin.heating_zone import zone_heat_flows_kw
from twin.machine import new_machine, step_machine
from twin.stage1_sequence import SequenceState, step_sequence

RESULTS_DIR = Path(__file__).resolve().parent.parent / "results" / "stage1"


def run_healthy(seed=settings.RANDOM_SEED, duration_s=settings.RUN_DURATION_S):
    """Run one healthy start-up, production and shut-down.

    Inputs: seed (noise seed), duration_s (simulated seconds).
    Output: pandas DataFrame with one row per RECORD_INTERVAL_S: sensor values
    (with noise), commands, the sequence phase and some true values from the
    twin for checking.
    """
    state, commands, rng = new_machine(seed)
    seq = SequenceState()
    dt_s = settings.TIME_STEP_S

    # Count steps with integers, so the simulated time does not drift
    # from adding 0.1 many thousand times.
    total_steps = round(duration_s / dt_s)
    steps_per_record = round(settings.RECORD_INTERVAL_S / dt_s)

    rows = []
    for step in range(total_steps + 1):
        if step % steps_per_record == 0:
            rows.append(make_row(state, commands, seq))
        if step == total_steps:
            break
        step_sequence(seq, commands, state.measured, state.time_s, dt_s)
        step_machine(state, commands, rng, dt_s)

    return pd.DataFrame(rows)


def make_row(state, commands, seq):
    """One row of the results table."""
    row = {"time_s": round(state.time_s, 3), "time_min": state.time_s / 60.0, "phase": seq.phase}
    row.update(state.measured)

    # Commands
    row["fan_speed_cmd_pct"] = commands.fan_speed_cmd_pct if commands.fan_run else 0.0
    row["burner_firing_cmd_pct"] = commands.burner_firing_cmd_pct
    row["chain_speed_cmd_m_per_min"] = commands.chain_speed_cmd_m_per_min if commands.chain_run else 0.0
    row["damper_cmd_pct"] = commands.damper_cmd_pct

    # True values from the twin (a real machine would not give these)
    row["true_zone_temp_c"] = state.zone_temp_c
    row["true_fan_current_a"] = state.fan_current_a
    for name, value in zone_heat_flows_kw(state).items():
        row["true_" + name] = value
    return row


def main():
    from twin.plots import plot_fan_start, plot_healthy_run

    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    run = run_healthy()
    run.to_csv(RESULTS_DIR / "healthy_run.csv", index=False)
    plot_healthy_run(run, RESULTS_DIR / "healthy_run.png")
    plot_fan_start(run, RESULTS_DIR / "fan_start.png")

    # Short summary in the terminal
    heat_up_end = run.loc[run["phase"] == "production", "time_min"].iloc[0]
    production = run[(run["phase"] == "production") & (run["time_min"] > heat_up_end + 5)]
    print(f"Simulated {run['time_min'].iloc[-1]:.0f} min, {len(run)} rows")
    print(f"Fabric started (zone at temperature) after {heat_up_end:.1f} min")
    print(f"Highest zone thermocouple reading: "
          f"{run[['zone_t1_c', 'zone_t2_c', 'zone_t3_c']].max().max():.1f} C "
          f"(set point {settings.ZONE_SETPOINT_C:.0f} C)")
    print(f"Highest fan current: {run['fan_current_a'].max():.1f} A "
          f"({100 * run['fan_current_a'].max() / settings.FAN_MOTOR_RATED_CURRENT_A:.0f} % of rated)")
    print(f"Fan current in production: {production['fan_current_a'].mean():.1f} A, "
          f"burner firing {production['burner_firing_fb_pct'].mean():.0f} %")
    print(f"Highest winding temperature: {run['fan_winding_temp_c'].max():.1f} C")
    print(f"Fan stopped after cool-down at {run.loc[run['phase'] == 'stopped', 'time_min'].iloc[0]:.1f} min")
    print(f"Written to {RESULTS_DIR}")


if __name__ == "__main__":
    main()
