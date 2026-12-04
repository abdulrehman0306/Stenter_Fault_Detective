"""Anomaly model: an Isolation Forest trained only on healthy runs.

The physics residuals check relations someone wrote down. The Isolation Forest
needs no such knowledge: it learns what normal combinations of simple
features look like and flags windows that do not fit.

How it works, in short: the forest builds many random trees, each splitting the
healthy windows at random features and random values. A window that is unlike
the healthy ones gets isolated after only a few splits; a normal one needs
many. The average number of splits gives the anomaly score.

Features are computed every WINDOW_STEP_S over the last WINDOW_S of raw PLC
tags, only in steady operation: the fan on and settled at its speed, and the
machine state unchanged for the whole window. Start-ups, stops and state
changes are left to the physics residuals.

There is one forest per machine part (fan, heating zone, damper, chain), each
on that part's few features. Two earlier versions caught nothing before any
trip, and both lessons are kept here:
  - judging start-ups and stops too: they are rare even on a healthy machine,
    so they set the threshold so low that no developing fault reached it;
  - one forest over all 13 features of that time: a tree only splits on the
    changed feature about once in 13 splits, so a window that is far off in one signal is
    hardly easier to isolate than a normal one.
"""

import numpy as np
import pandas as pd
from sklearn.ensemble import IsolationForest

from detective.residuals import TCS, with_time_index

WINDOW_S = 60
WINDOW_STEP_S = 10
PERSISTENCE_WINDOWS = 3          # anomalous this many windows in a row (30 s) before a warning
SCORE_MARGIN = 0.02              # threshold just below the lowest healthy training score
RANDOM_STATE = 7

# Machine part -> its features. A forest per part keeps each one small.
PARTS = {
    "fan": ["fan speed mean", "fan speed spread", "fan current mean", "fan current spread",
            "winding temperature rise", "fan feedback missing"],
    "heating zone": ["zone temperature mean", "thermocouple spread", "thermocouple spread variation",
                     "burner output mean"],
    "damper": ["damper error mean", "damper error spread"],
    "chain": ["chain gap mean", "chain speed mean"],
}


def window_features(run):
    """Simple features over a moving window. Output: DataFrame indexed by sim time (window end)."""
    run = with_time_index(run)
    window = f"{WINDOW_S}s"
    rolling = run.rolling(window)
    spread = run[TCS].max(axis=1) - run[TCS].min(axis=1)
    fan_on = run["Fan/RunCommand"].astype(bool)
    feedback_missing = (fan_on & ~run["Fan/RunningFeedback"].astype(bool)).astype(float)
    damper_error = run["ExhaustDamper/Command"] - run["ExhaustDamper/Position"]
    # Winding temperature one window earlier (samples are not evenly spaced, so interpolate)
    times_s = run["sim_time_s"].to_numpy()
    winding = run["Fan/WindingTemperature"]
    winding_before = np.interp(times_s - WINDOW_S, times_s, winding.to_numpy())

    features = pd.DataFrame({
        "fan speed mean": rolling["Fan/SpeedFeedback"].mean(),
        "fan speed spread": rolling["Fan/SpeedFeedback"].std(),
        "fan current mean": rolling["Fan/MotorCurrent"].mean(),
        "fan current spread": rolling["Fan/MotorCurrent"].std(),
        # C per minute over the window
        "winding temperature rise": (winding - winding_before) * 60.0 / WINDOW_S,
        "zone temperature mean": rolling["HeatingZone/ControlledTemperature"].mean(),
        "thermocouple spread": spread.rolling(window).mean(),
        "thermocouple spread variation": spread.rolling(window).std(),
        "burner output mean": rolling["HeatingZone/BurnerOutput"].mean(),
        "damper error mean": damper_error.rolling(window).mean(),
        "damper error spread": damper_error.rolling(window).std(),
        "chain gap mean": (run["ChainConveyor/LeftSpeed"] - run["ChainConveyor/RightSpeed"]).rolling(window).mean(),
        "chain speed mean": rolling["ChainConveyor/LeftSpeed"].mean(),
        "fan feedback missing": feedback_missing.rolling(window).mean(),
    }, index=run.index)

    # One feature row every WINDOW_STEP_S, only with a full window and the fan commanded on
    features["sim_time_s"] = run["sim_time_s"].to_numpy()
    step = (features["sim_time_s"] // WINDOW_STEP_S).diff().fillna(1) > 0
    full = features["sim_time_s"] - features["sim_time_s"].iloc[0] >= WINDOW_S
    fan_speed = run["Fan/SpeedFeedback"]
    state_code = run["Machine/StateName"].astype("category").cat.codes.astype(float)
    steady = ((fan_on.astype(float).rolling(window).min() > 0.5)
              & (fan_speed.rolling(window).min() > 0.97 * fan_speed.rolling(window).max())
              & (state_code.rolling(window).min() == state_code.rolling(window).max()))
    keep = step & full & steady
    features = features[keep].set_index("sim_time_s")
    return features.dropna()


def fit_anomaly_model(healthy_runs):
    """Train one Isolation Forest per part on healthy windows only.

    Output: dict with, per part, the forest and its threshold (just below the
    lowest healthy training score of that part).
    """
    windows = pd.concat([window_features(run) for run in healthy_runs])
    parts = {}
    for part, columns in PARTS.items():
        forest = IsolationForest(n_estimators=300, random_state=RANDOM_STATE)
        forest.fit(windows[columns].to_numpy())
        scores = forest.score_samples(windows[columns].to_numpy())
        parts[part] = {"forest": forest, "threshold": float(scores.min() - SCORE_MARGIN)}
    return {"parts": parts, "training_windows": len(windows),
            "feature_mean": windows.mean().to_dict(), "feature_std": windows.std().replace(0, 1e-9).to_dict()}


def anomaly_scores(run, anomaly_model):
    """Score every window of a run.

    Output: DataFrame indexed by window end, with per part "<part> margin"
    (score minus threshold, below 0 = unlike any healthy window), "margin"
    (the lowest part), "anomalous" (a part below 0 for PERSISTENCE_WINDOWS in a
    row) and "clue" (that part and its feature furthest from healthy).
    """
    features = window_features(run)
    if features.empty:
        return pd.DataFrame(columns=["margin", "anomalous", "clue"])
    result = pd.DataFrame(index=features.index)
    persistent = {}
    for part, columns in PARTS.items():
        forest = anomaly_model["parts"][part]
        margin = forest["forest"].score_samples(features[columns].to_numpy()) - forest["threshold"]
        result[f"{part} margin"] = margin
        below = pd.Series(margin < 0, index=features.index).astype(int)
        persistent[part] = below.rolling(PERSISTENCE_WINDOWS).sum().eq(PERSISTENCE_WINDOWS)
    result["margin"] = result[[f"{part} margin" for part in PARTS]].min(axis=1)
    persistent = pd.DataFrame(persistent)
    result["anomalous"] = persistent.any(axis=1)

    # The clue: the first part that is anomalous, and its feature furthest from its
    # healthy average (in healthy standard deviations)
    z = ((features - pd.Series(anomaly_model["feature_mean"])) / pd.Series(anomaly_model["feature_std"])).abs()
    clues = []
    for time_s, row in persistent.iterrows():
        parts = [part for part in PARTS if row[part]]
        if not parts:
            clues.append(None)
            continue
        part = parts[0]
        clues.append(f"{part}: {z.loc[time_s, PARTS[part]].idxmax()}")
    result["clue"] = clues
    return result
