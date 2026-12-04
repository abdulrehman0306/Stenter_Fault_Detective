"""Physics residuals: each sensor compared with what it should read.

A residual is "measured minus expected". On a healthy machine it stays inside a
narrow band; a developing fault pushes it out. The expected value comes from
physics and from neighbouring sensors, never from the fault itself:

  thermocouples   each one against the median of the three (they sit in the same
                  zone, so they must agree), and how jumpy each one is
  fan current     against the fan law: torque grows with speed squared and with
                  air density, current grows with torque
  fan speed       dips while the speed command is steady (the VFD lost its supply)
  damper          position against an actuator that moves at its normal speed
                  towards the command
  chain           follower (right) speed against the master (left)

Model constants (fan law coefficients, damper speed) and the healthy bands are
learned from healthy training runs only (see fit_residual_model). Everything is
causal: each value only uses data up to that moment, as it would live.

Input of every function: a run as a DataFrame with one row per sample, the
column sim_time_s, and the PLC tags under their OPC UA names (gateway/tags.py).
"""

import numpy as np
import pandas as pd

import settings

TCS = ["HeatingZone/T1", "HeatingZone/T2", "HeatingZone/T3"]
FAN_REFERENCE_RPM = settings.FAN_MOTOR_RATED_SPEED_RPM

# Smallest band half-widths (in each residual's unit), so a band learned from
# very quiet training data is never narrower than the sensor noise allows.
BAND_FLOOR = {
    "tc_vs_others": 1.0,       # C
    "tc_jumpiness": 0.5,       # C
    "fan_current": 0.3,        # A
    "fan_speed_dip": 20.0,     # rpm
    "damper": 2.0,             # %
    "chain": 0.3,              # % of the master speed
}
PERSISTENCE_SAMPLES = 5        # a residual must stay out of its band this many samples in a row
# Intermittent faults give short events, not a lasting shift: a fan speed dip
# lasts a second or two, so "5 samples in a row" would ignore it. These
# residuals warn on how often they leave the band instead: this many separate
# excursions within this many seconds.
EVENT_RULES = {"fan speed dips": (3, 300.0)}


# Which residual belongs to which family (for bands and floors), and what it says in words
RESIDUALS = {
    "T1 vs other thermocouples": ("tc_vs_others", "C"),
    "T2 vs other thermocouples": ("tc_vs_others", "C"),
    "T3 vs other thermocouples": ("tc_vs_others", "C"),
    "T1 jumpiness": ("tc_jumpiness", "C"),
    "T2 jumpiness": ("tc_jumpiness", "C"),
    "T3 jumpiness": ("tc_jumpiness", "C"),
    "fan current vs fan law": ("fan_current", "A"),
    "fan speed dips": ("fan_speed_dip", "rpm"),
    "damper position vs actuator model": ("damper", "%"),
    "chain follower vs master": ("chain", "%"),
}


def with_time_index(run):
    """Same data, indexed by simulated time, so rolling windows are in seconds."""
    indexed = run.copy()
    indexed.index = pd.to_timedelta(run["sim_time_s"], unit="s")
    return indexed


def fan_command_steady(run):
    """True where the fan is commanded on and its speed command has not changed for 60 s."""
    command = run["Fan/SpeedCommand"]
    unchanged = command.rolling("60s").max() - command.rolling("60s").min() < 0.5
    return run["Fan/RunCommand"].astype(bool) & unchanged & (command > 10)


def fan_steady(run):
    """Command steady and the speed itself steady for 60 s (not on the start ramp).

    While the wheel speeds up the motor draws extra current for the acceleration,
    which the fan law does not describe.
    """
    speed = run["Fan/SpeedFeedback"]
    speed_settled = speed.rolling("60s").min() > 0.97 * speed.rolling("60s").max()
    return fan_command_steady(run) & speed_settled


def fan_law_inputs(run):
    """(speed / reference)^2 x relative air density, the part of the fan torque that changes.

    Air density is taken from the median thermocouple, which stays right when one sensor fails.
    """
    zone_c = run[TCS].median(axis=1)
    density_ratio = (273.15 + settings.AMBIENT_TEMP_C) / (273.15 + zone_c)
    return (run["Fan/SpeedFeedback"] / FAN_REFERENCE_RPM) ** 2 * density_ratio


def damper_model(run, rate_pct_per_s):
    """Where a healthy damper would be: it moves towards the command at its normal speed."""
    times_s = run["sim_time_s"].to_numpy()
    command = run["ExhaustDamper/Command"].to_numpy()
    position = np.empty(len(run))
    position[0] = run["ExhaustDamper/Position"].iloc[0]
    for i in range(1, len(run)):
        max_move = rate_pct_per_s * (times_s[i] - times_s[i - 1])
        position[i] = position[i - 1] + np.clip(command[i] - position[i - 1], -max_move, max_move)
    return pd.Series(position, index=run.index)


def compute_residuals(run, model):
    """All residuals of one run. Output: DataFrame (one column per residual, NaN where not valid)."""
    run = with_time_index(run)
    out = pd.DataFrame(index=run.index)

    # Thermocouples: 10 s averages against their median; jumpiness = 30 s spread of the difference
    smooth = run[TCS].rolling("10s").mean()
    median_smooth = smooth.median(axis=1)
    median_raw = run[TCS].median(axis=1)
    for i, tc in enumerate(TCS, start=1):
        out[f"T{i} vs other thermocouples"] = smooth[tc] - median_smooth
        out[f"T{i} jumpiness"] = (run[tc] - median_raw).rolling("30s").std()

    # Fan current against the fan law, only with the fan running steadily (no ramps)
    steady = fan_steady(run)
    expected_a = model["fan_current_a0"] + model["fan_current_a1"] * fan_law_inputs(run)
    out["fan current vs fan law"] = (run["Fan/MotorCurrent"] - expected_a).where(steady).rolling("60s").mean()

    # Fan speed: dips below its recent highest value while the command is steady.
    # (Not "fan_steady": that would hide the very dips this looks for.)
    recent_max = run["Fan/SpeedFeedback"].rolling("60s").max()
    out["fan speed dips"] = (run["Fan/SpeedFeedback"] - recent_max).where(fan_command_steady(run))

    # Damper against a healthy actuator following the same commands
    out["damper position vs actuator model"] = run["ExhaustDamper/Position"] - damper_model(
        run, model["damper_rate_pct_per_s"])

    # Chain: how far the follower is behind the master, in % of the master speed.
    # Only at a settled speed: while the drives speed up or slow down (start,
    # operator speed change) they are briefly apart even when healthy.
    left = run["ChainConveyor/LeftSpeed"]
    settled = left.rolling("60s").min() > 0.97 * left.rolling("60s").max()
    running = run["ChainConveyor/RunCommand"].astype(bool) & (left > 5.0) & settled
    gap_pct = ((left - run["ChainConveyor/RightSpeed"]) / left * 100.0).where(running)
    out["chain follower vs master"] = gap_pct.rolling("60s").mean().where(running)

    out.index = run["sim_time_s"].to_numpy()
    return out


def fit_residual_model(healthy_runs):
    """Learn the model constants and the healthy band of every residual, from healthy runs only.

    Output: dict with fan law coefficients, damper speed and bands {name: (low, high)}.
    """
    # Fan law: current = a0 + a1 x (speed^2 x density), least squares over steady running
    x_parts, y_parts, damper_rates = [], [], []
    for run in healthy_runs:
        indexed = with_time_index(run)
        steady = fan_steady(indexed)
        x_parts.append(fan_law_inputs(indexed)[steady].to_numpy())
        y_parts.append(indexed["Fan/MotorCurrent"][steady].to_numpy())

        # Damper speed: how fast it moved while it was clearly travelling to a new command
        moving = (indexed["ExhaustDamper/Command"] - indexed["ExhaustDamper/Position"]).abs() > 5.0
        rate = indexed["ExhaustDamper/Position"].diff().abs() / indexed["sim_time_s"].diff()
        damper_rates.append(rate[moving].to_numpy())
    x = np.concatenate(x_parts)
    y = np.concatenate(y_parts)
    a1, a0 = np.polyfit(x, y, 1)
    rates = np.concatenate(damper_rates)
    rates = rates[np.isfinite(rates)]
    if len(rates) == 0:
        raise ValueError("the training runs never move the damper, so its normal speed cannot be learned")
    model = {"fan_current_a0": float(a0), "fan_current_a1": float(a1),
             "damper_rate_pct_per_s": float(np.median(rates))}

    # Bands: the healthy range of each residual, widened by half its width (at least the floor)
    residuals = pd.concat([compute_residuals(run, model) for run in healthy_runs])
    bands = {}
    for name, (family, _) in RESIDUALS.items():
        values = residuals[name].dropna()
        low, high = float(values.min()), float(values.max())
        margin = max(0.5 * (high - low), BAND_FLOOR[family])
        bands[name] = (low - margin, high + margin)
    model["bands"] = bands
    return model


def residual_alarms(residuals, model):
    """Where each residual has been out of its band for PERSISTENCE_SAMPLES in a row
    (or, for EVENT_RULES residuals, left its band often enough).

    Output: DataFrame of booleans, same shape as residuals.
    """
    alarms = pd.DataFrame(index=residuals.index)
    times = pd.to_timedelta(residuals.index, unit="s")
    for name, (low, high) in model["bands"].items():
        outside = (residuals[name] < low) | (residuals[name] > high)
        if name in EVENT_RULES:
            count, within_s = EVENT_RULES[name]
            starts = (outside & ~outside.shift(1, fill_value=False)).astype(int)
            recent = pd.Series(starts.to_numpy(), index=times).rolling(f"{within_s:.0f}s").sum()
            alarms[name] = (recent >= count).to_numpy()
        else:
            alarms[name] = outside.astype(int).rolling(PERSISTENCE_SAMPLES).sum().eq(PERSISTENCE_SAMPLES).to_numpy()
    return alarms
