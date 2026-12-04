"""The Fault Detective's detection: physics residuals and the anomaly model together.

A warning is raised when either method flags the machine: a residual out of
its healthy band, or the Isolation Forest finding a window unlike any healthy
one. The first method to fire, and what it looked at, is the "first clue".
"""

import pandas as pd

from detective.anomaly import anomaly_scores, fit_anomaly_model
from detective.residuals import compute_residuals, fit_residual_model, residual_alarms

MERGE_GAP_S = 120.0     # warnings closer together than this count as one episode


def fit(healthy_runs):
    """Learn everything from healthy runs only. Output: the detector model (dict)."""
    return {"residual": fit_residual_model(healthy_runs), "anomaly": fit_anomaly_model(healthy_runs)}


def detect(run, model):
    """Run the detector over a recorded run, as it would have run live.

    Output: dict with
        flags     DataFrame indexed by sim time: one column per residual alarm, plus "anomaly model"
        clues     list of (sim time, method, clue) for every moment a new alarm starts
        episodes  list of (start_s, end_s) of warning periods
    """
    residuals = compute_residuals(run, model["residual"])
    flags = residual_alarms(residuals, model["residual"])
    scores = anomaly_scores(run, model["anomaly"])

    # Put the anomaly flags (one per window) on the residual time axis: a window
    # result holds until the next window.
    if len(scores):
        anomalous = scores["anomalous"].astype(float).reindex(flags.index, method="ffill").fillna(0)
        clue = scores["clue"].reindex(flags.index, method="ffill")
    else:
        anomalous = pd.Series(0.0, index=flags.index)
        clue = pd.Series(None, index=flags.index)
    flags["anomaly model"] = anomalous > 0.5

    clues = []
    started = flags & ~flags.shift(1, fill_value=False)
    for time_s, row in started.iterrows():
        for name in row.index[row.to_numpy()]:
            if name == "anomaly model":
                clues.append((float(time_s), "anomaly model", f"unusual {clue.loc[time_s]}"))
            else:
                clues.append((float(time_s), "physics residual", name))

    any_flag = flags.any(axis=1)
    episodes = []
    for time_s, active in any_flag.items():
        if not active:
            continue
        if episodes and time_s - episodes[-1][1] <= MERGE_GAP_S:
            episodes[-1][1] = float(time_s)
        else:
            episodes.append([float(time_s), float(time_s)])
    return {"flags": flags, "residuals": residuals, "scores": scores, "clues": clues,
            "episodes": [tuple(episode) for episode in episodes]}


def first_warning(result, after_s=None):
    """The first warning (optionally only after a time). Output: (time, method, clue) or None."""
    for time_s, method, clue in result["clues"]:
        if after_s is None or time_s >= after_s:
            return time_s, method, clue
    return None


def first_by_method(result, method, after_s=None):
    """The first warning of one method ('physics residual' or 'anomaly model'), or None."""
    for time_s, found_method, clue in result["clues"]:
        if found_method == method and (after_s is None or time_s >= after_s):
            return time_s, method, clue
    return None
