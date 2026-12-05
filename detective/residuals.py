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
  heat balance    each thermocouple against the zone temperature that the burner
                  power and the heat losses explain (added in Stage 6)
  burner          firing feedback against the PLC's firing command, through
                  the normal lag of the gas valve and flame (added in Stage 6)

Model constants (fan law coefficients, damper speed) and the healthy bands are
learned from healthy training runs only (see fit_residual_model). Everything is
causal: each value only uses data up to that moment, as it would live.

Input of every function: a run as a DataFrame with one row per sample, the
column sim_time_s, and the PLC tags under their OPC UA names (gateway/tags.py).
"""

import numpy as np
import pandas as pd
from scipy.optimize import nnls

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
    "heat_balance": 2.0,       # C
    "burner": 2.0,             # % firing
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
    "T1 vs heat balance": ("heat_balance", "C"),
    "T2 vs heat balance": ("heat_balance", "C"),
    "T3 vs heat balance": ("heat_balance", "C"),
    "burner firing vs command": ("burner", "%"),
}

# Heat balance: the zone temperature is predicted over this horizon, starting
# from the measured temperature HEAT_BALANCE_HORIZON_S ago and driven only by
# what went in and out since (burner, fan, exhaust, walls, fabric). Short
# enough that small model errors stay small, long enough that a sensor that
# drifts or jumps away from the truth shows.
HEAT_BALANCE_HORIZON_S = 600.0
HEAT_BALANCE_STEP_S = 5.0
# The simulation's warm start sets the zone temperature at once in the first
# seconds of a run (it stands for a machine still warm from an earlier shift).
# No heat balance explains that jump, so the prediction starts after it.
HEAT_BALANCE_SKIP_AT_START_S = 30.0
# A 60 s mean over only the valid samples needs at least this many of them. With
# fewer (the fan or chain just stopped counting as steady), the "mean" would be
# one or two left-over samples, for example a restart surge.
MIN_SAMPLES_PER_MINUTE = 30


def with_time_index(run):
    """Same data, indexed by simulated time, so rolling windows are in seconds."""
    indexed = run.copy()
    indexed.index = pd.to_timedelta(run["sim_time_s"], unit="s")
    return indexed


def full_minute(run):
    """True once a whole minute of data lies behind a sample: a 60 s window
    holding only the first few samples must not count as "steady"."""
    return run["sim_time_s"] - run["sim_time_s"].iloc[0] >= 60.0


def fan_command_steady(run):
    """True where the fan is commanded on and its speed command has not changed for 60 s."""
    command = run["Fan/SpeedCommand"]
    unchanged = command.rolling("60s").max() - command.rolling("60s").min() < 0.5
    return run["Fan/RunCommand"].astype(bool) & unchanged & (command > 10) & full_minute(run)


def fan_steady(run):
    """Command steady and the speed itself steady for 60 s (not on the start ramp).

    While the wheel speeds up the motor draws extra current for the acceleration,
    which the fan law does not describe. Nor does it describe a fan whose VFD has
    lost its supply for a moment (run feedback off): the current drops to zero
    while the wheel coasts, then overshoots on the restart. So the run feedback
    must have been on for the whole minute.
    """
    speed = run["Fan/SpeedFeedback"]
    speed_settled = speed.rolling("60s").min() > 0.97 * speed.rolling("60s").max()
    driven = run["Fan/RunningFeedback"].astype(float).rolling("60s").min() > 0.5
    return fan_command_steady(run) & speed_settled & driven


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


def heat_balance_inputs(times_s, run):
    """The heat flow terms on a regular time grid, as columns of a matrix.

    The heat balance of the zone, in K per second:
        dT/dt = b x firing + f x (fan speed / reference)^3
                - (w + d x damper + v x chain speed) x (T - ambient)
    burner in, fan power in, losses out through walls, exhaust and fabric.
    The coefficients b, f, w, d, v are learned from healthy runs (fit_heat_balance).
    Output: (inputs dict of arrays on times_s, median thermocouple on times_s).
    """
    # The last sample at or before each grid time (no look into the next sample)
    at_or_before = np.searchsorted(run["sim_time_s"].to_numpy(), times_s, side="right") - 1
    def on_grid(column):
        return run[column].to_numpy(dtype=float)[at_or_before]
    inputs = {
        "firing_pct": on_grid("HeatingZone/BurnerFiringFeedback"),
        "fan_cubed": (on_grid("Fan/SpeedFeedback") / FAN_REFERENCE_RPM) ** 3,
        "damper_pct": on_grid("ExhaustDamper/Position"),
        "chain_m_per_min": (on_grid("ChainConveyor/LeftSpeed") + on_grid("ChainConveyor/RightSpeed")) / 2.0,
    }
    median_c = run[TCS].median(axis=1).to_numpy()[at_or_before]
    return inputs, median_c


def heat_balance_rate(coefficients, inputs, index, zone_c):
    """dT/dt in K/s from the learned coefficients, at grid positions index, for zone temperatures zone_c."""
    above_ambient_k = zone_c - settings.AMBIENT_TEMP_C
    losses_per_k = (coefficients["walls"] + coefficients["damper"] * inputs["damper_pct"][index]
                    + coefficients["chain"] * inputs["chain_m_per_min"][index])
    return (coefficients["burner"] * inputs["firing_pct"][index] + coefficients["fan"] * inputs["fan_cubed"][index]
            - losses_per_k * above_ambient_k)


def fit_heat_balance(healthy_runs):
    """Learn the heat balance coefficients (least squares on the temperature change).

    Every term has a known sign (the burner and the fan only add heat, walls,
    exhaust and fabric only take it away), so the fit keeps all coefficients at
    zero or above (non-negative least squares). Without that, two terms that
    happen to move together in the training data can trade off against each
    other and give a model that fits but makes no physical sense.
    Output: dict burner, fan, walls, damper, chain (K/s per unit of each term).
    """
    rows, targets = [], []
    for run in healthy_runs:
        first_s = run["sim_time_s"].iloc[0] + HEAT_BALANCE_SKIP_AT_START_S
        times_s = np.arange(first_s, run["sim_time_s"].iloc[-1], HEAT_BALANCE_STEP_S)
        inputs, median_c = heat_balance_inputs(times_s, run)
        # Rate of change over one minute, centred (fine for learning, not used live)
        smooth_c = pd.Series(median_c).rolling(12, center=True).mean().to_numpy()
        rate_k_per_s = np.gradient(smooth_c, HEAT_BALANCE_STEP_S)
        above_ambient_k = smooth_c - settings.AMBIENT_TEMP_C
        columns = np.column_stack([inputs["firing_pct"], inputs["fan_cubed"], -above_ambient_k,
                                   -inputs["damper_pct"] * above_ambient_k,
                                   -inputs["chain_m_per_min"] * above_ambient_k])
        valid = np.isfinite(rate_k_per_s) & np.isfinite(columns).all(axis=1)
        rows.append(columns[valid])
        targets.append(rate_k_per_s[valid])
    solution, _ = nnls(np.concatenate(rows), np.concatenate(targets))
    return dict(zip(["burner", "fan", "walls", "damper", "chain"], (float(x) for x in solution)))


def heat_balance_prediction(run, coefficients):
    """Zone temperature the heat balance explains, every HEAT_BALANCE_STEP_S.

    For each moment t: start from the measured median thermocouple at
    t - HEAT_BALANCE_HORIZON_S and step the heat balance forward to t, with the
    burner, fan, damper and chain values measured in between. Causal: only data
    up to t is used. Output: Series indexed by sim time (NaN before the first full horizon).
    """
    first_s = run["sim_time_s"].iloc[0] + HEAT_BALANCE_SKIP_AT_START_S
    times_s = np.arange(first_s, run["sim_time_s"].iloc[-1] + 1e-9, HEAT_BALANCE_STEP_S)
    steps = int(round(HEAT_BALANCE_HORIZON_S / HEAT_BALANCE_STEP_S))
    if len(times_s) <= steps:
        return pd.Series(dtype=float)
    inputs, median_c = heat_balance_inputs(times_s, run)
    # All predictions at once: one start per grid point, stepped forward together
    starts = np.arange(len(times_s) - steps)
    zone_c = median_c[starts].copy()
    for k in range(steps):
        zone_c += HEAT_BALANCE_STEP_S * heat_balance_rate(coefficients, inputs, starts + k, zone_c)
    return pd.Series(zone_c, index=times_s[starts + steps])


def burner_model(run, time_constant_s):
    """Firing a healthy burner would show: the PLC command through the valve and flame lag
    (first order, exact for each sample interval), and nothing while the burner is not enabled.
    It starts from the first measured value, as the damper model does."""
    times_s = run["sim_time_s"].to_numpy()
    command = run["HeatingZone/BurnerFiringCommand"].to_numpy(dtype=float)
    enabled = run["HeatingZone/BurnerEnable"].astype(bool).to_numpy()
    firing = np.zeros(len(run))
    firing[0] = run["HeatingZone/BurnerFiringFeedback"].iloc[0]
    for i in range(1, len(run)):
        if not enabled[i]:
            continue
        follow = 1.0 - np.exp(-(times_s[i] - times_s[i - 1]) / time_constant_s)
        firing[i] = firing[i - 1] + (command[i] - firing[i - 1]) * follow
    return pd.Series(firing, index=run.index)


def fit_burner_lag(healthy_runs):
    """The valve and flame lag (s) that best explains the firing feedback, from healthy runs."""
    candidates_s = np.arange(2.0, 30.1, 1.0)
    errors = []
    for time_constant_s in candidates_s:
        squared = [((run["HeatingZone/BurnerFiringFeedback"] - burner_model(run, time_constant_s)) ** 2).mean()
                   for run in healthy_runs]
        errors.append(np.mean(squared))
    return float(candidates_s[int(np.argmin(errors))])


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
    out["fan current vs fan law"] = ((run["Fan/MotorCurrent"] - expected_a).where(steady)
                                     .rolling("60s", min_periods=MIN_SAMPLES_PER_MINUTE).mean())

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
    settled = (left.rolling("60s").min() > 0.97 * left.rolling("60s").max()) & full_minute(run)
    running = run["ChainConveyor/RunCommand"].astype(bool) & (left > 5.0) & settled
    gap_pct = ((left - run["ChainConveyor/RightSpeed"]) / left * 100.0).where(running)
    out["chain follower vs master"] = (gap_pct.rolling("60s", min_periods=MIN_SAMPLES_PER_MINUTE).mean()
                                       .where(running))

    # Burner: firing feedback against a healthy valve following the PLC's command (30 s mean)
    firing_error = run["HeatingZone/BurnerFiringFeedback"] - burner_model(run, model["burner_lag_s"])
    out["burner firing vs command"] = firing_error.rolling("30s").mean()

    out.index = run["sim_time_s"].to_numpy()

    # Heat balance: each thermocouple (10 s mean) against the temperature the heat flows explain
    predicted_c = heat_balance_prediction(run.reset_index(drop=True), model["heat_balance"])
    if len(predicted_c):
        # Each sample is compared with the latest prediction made up to its own time
        latest = np.searchsorted(predicted_c.index.to_numpy(), out.index.to_numpy(), side="right") - 1
        on_samples = np.where(latest >= 0, predicted_c.to_numpy()[np.maximum(latest, 0)], np.nan)
        for i, tc in enumerate(TCS, start=1):
            out[f"T{i} vs heat balance"] = smooth[tc].to_numpy() - on_samples
    else:
        for i in range(1, 4):
            out[f"T{i} vs heat balance"] = np.nan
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
             "damper_rate_pct_per_s": float(np.median(rates)),
             "heat_balance": fit_heat_balance(healthy_runs),
             "burner_lag_s": fit_burner_lag(healthy_runs)}

    # Bands: the healthy range of each residual, widened by half its width (at least the floor)
    residuals = pd.concat([compute_residuals(run, model) for run in healthy_runs])
    bands = {}
    for name, (family, _) in RESIDUALS.items():
        values = residuals[name].dropna()
        if values.empty:
            # A band of NaN would never alarm: the check would be off without anyone knowing
            raise ValueError(f"the training runs give no values for '{name}' (too short or never in that state)")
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
