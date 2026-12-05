"""Stage 6: from a warning to advice a person can act on.

For one moment of a run (the moment of a warning, or "now" when live):

  rank_components   the top 3 suspected components, each with a short evidence
                    sentence and what a technician should check
  time_to_trip      when the PLC would trip if nothing changes, from the trend
                    of the value that is heading for its trip limit
  advise            the three advice codes for the PLC: warning level,
                    component and the safe action the operator may accept

Evidence comes from the physics residuals (how far each one is outside its
healthy band) and, more weakly, from the anomaly model (which part looks
unusual). Only data up to the moment itself is used.
"""

import numpy as np

import settings

TC_NAMES = {1: "T1", 2: "T2", 3: "T3"}
COMPONENT_NAMES = settings.ADVICE_COMPONENTS

# What a technician should check, in plain language
CHECKS = {
    1: "Check thermocouple T1 at the next stop: terminals in the head, compensating cable, "
       "and compare it with a hand-held probe in the zone.",
    2: "Check thermocouple T2 at the next stop: terminals in the head, compensating cable, "
       "and compare it with a hand-held probe in the zone.",
    3: "Check thermocouple T3 at the next stop: terminals in the head, compensating cable, "
       "and compare it with a hand-held probe in the zone.",
    4: "Listen to and feel the fan motor bearings (noise, heat, vibration), check the grease, "
       "and turn the fan by hand at the next stop: it should turn freely.",
    5: "Check the VFD line contactor: coil voltage, its control circuit terminals and the main contacts "
       "for burning. Look at the VFD fault log for supply drop-outs.",
    6: "Check the exhaust damper linkage and blade bearings for dirt or lint, and that the actuator "
       "moves the damper the full stroke by hand-operation.",
    7: "Check the follower chain drive: encoder or speed feedback, the coupling, and the chain for "
       "a stiff section or a worn sprocket.",
    8: "Check the burner gas valve: does it close when the firing command goes down? Check the "
       "actuator linkage and the valve position feedback. Do not restart the burner until it is checked.",
}

# Which advice the PLC may be asked to apply, per component (see the PLC's section 3b).
# Thermocouples and damper: nothing to do while running; the PLC's own interlock
# still watches them, so the check waits for the next planned stop.
SAFE_ACTION_FOR = {1: 0, 2: 0, 3: 0, 4: 1, 5: 3, 6: 0, 7: 2, 8: 3}

ALARM_SOON_MIN = 10.0        # trip expected within this many minutes -> warning code 3
# Time to trip: straight line through the last 2 minutes. (5 minutes was tried
# first: at an early warning that window reaches back before the fault started,
# so the line follows the old, healthy behaviour instead of the fault.)
TREND_WINDOW_S = 120.0
LOOK_BACK_S = 60.0           # evidence: the worst residual value over the last minute

# Residual -> (component, weight). A thermocouple residual names its own sensor.
RESIDUAL_EVIDENCE = {
    "T1 vs other thermocouples": (1, 1.0), "T2 vs other thermocouples": (2, 1.0),
    "T3 vs other thermocouples": (3, 1.0),
    "T1 jumpiness": (1, 1.0), "T2 jumpiness": (2, 1.0), "T3 jumpiness": (3, 1.0),
    "fan current vs fan law": (4, 1.0),
    "fan speed dips": (5, 1.0),
    "damper position vs actuator model": (6, 1.0),
    "chain follower vs master": (7, 1.0),
}
# Burner firing against its command, by direction:
#   above the command: the modulating valve does not close -> the gas valve
#   below the command: the burner went out while the PLC wanted it. The PLC only
#     allows the burner with the fan's run feedback on, so a fan supply that drops
#     out for a moment shuts the burner too (often too short to see in 1 s samples).
#     Mostly the fan's line contactor, partly the burner itself.
BURNER_ABOVE_COMMAND = [(8, 1.0)]
BURNER_BELOW_COMMAND = [(5, 0.6), (8, 0.4)]
# The anomaly model only says which part looks unusual, so it adds a little to each component of that part
ANOMALY_EVIDENCE = {"fan": [4, 5], "heating zone": [1, 2, 3, 8], "damper": [6], "chain": [7]}
ANOMALY_WEIGHT = 0.3
HEAT_BALANCE_WEIGHT = 1.0
MAX_EXCEEDANCE = 10.0        # one wild residual must not drown everything else


def exceedance(value, band):
    """How far a value is outside its band, in band half-widths (0 inside)."""
    low, high = band
    half_width = (high - low) / 2.0
    if not np.isfinite(value):
        return 0.0
    if value > high:
        return min((value - high) / half_width, MAX_EXCEEDANCE)
    if value < low:
        return min((low - value) / half_width, MAX_EXCEEDANCE)
    return 0.0


def worst_recent(series, at_s, look_back_s=LOOK_BACK_S):
    """The value furthest from zero in (at_s - look_back_s, at_s], or NaN."""
    recent = series[(series.index > at_s - look_back_s) & (series.index <= at_s)].dropna()
    if recent.empty:
        return np.nan
    return float(recent.iloc[np.argmax(np.abs(recent.to_numpy()))])


def latest(series, at_s):
    recent = series[series.index <= at_s].dropna()
    return float(recent.iloc[-1]) if len(recent) else np.nan


def heat_balance_view(residuals, bands, at_s):
    """What the heat balance says about the thermocouples.

    Output: dict with, per thermocouple, its distance from the heat balance (C)
    and whether it is outside the healthy band, plus "zone_really_hot": all three
    agree with the heat balance (the zone temperature is real, not a sensor fault).
    """
    view = {"off_c": {}, "outside": {}}
    for n in (1, 2, 3):
        name = f"T{n} vs heat balance"
        value = worst_recent(residuals[name], at_s)
        view["off_c"][n] = value
        view["outside"][n] = exceedance(value, bands[name]) > 0
    view["known"] = all(np.isfinite(v) for v in view["off_c"].values())
    view["all_agree"] = view["known"] and not any(view["outside"].values())
    return view


def component_scores(result, model, at_s):
    """Evidence score of every component at one moment.

    Input: result of detector.detect, the detector model, the moment (sim s).
    Output: dict component code -> (score, list of (weight x exceedance, residual name, value)).
    """
    residuals = result["residuals"]
    bands = model["residual"]["bands"]
    scores = {code: [0.0, []] for code in COMPONENT_NAMES if code}

    for name, (code, weight) in RESIDUAL_EVIDENCE.items():
        value = worst_recent(residuals[name], at_s)
        amount = weight * exceedance(value, bands[name])
        if amount > 0:
            scores[code][0] += amount
            scores[code][1].append((amount, name, value))

    name = "burner firing vs command"
    value = worst_recent(residuals[name], at_s)
    amount = exceedance(value, bands[name])
    if amount > 0:
        for code, weight in (BURNER_ABOVE_COMMAND if value > 0 else BURNER_BELOW_COMMAND):
            scores[code][0] += weight * amount
            scores[code][1].append((weight * amount, name, value))

    # Heat balance: a thermocouple that disagrees with it, while the others agree,
    # is a sensor fault. All three away from it in the same direction means heat
    # nobody commanded: more likely the burner.
    view = heat_balance_view(residuals, bands, at_s)
    if view["known"]:
        outside = [n for n in (1, 2, 3) if view["outside"][n]]
        if 0 < len(outside) < 3:
            for n in outside:
                amount = HEAT_BALANCE_WEIGHT * exceedance(view["off_c"][n], bands[f"T{n} vs heat balance"])
                scores[n][0] += amount
                scores[n][1].append((amount, f"T{n} vs heat balance", view["off_c"][n]))
        elif len(outside) == 3 and all(view["off_c"][n] > 0 for n in outside):
            amount = HEAT_BALANCE_WEIGHT * min(exceedance(view["off_c"][n], bands[f"T{n} vs heat balance"])
                                               for n in outside)
            scores[8][0] += amount
            scores[8][1].append((amount, "zone vs heat balance", float(np.median(list(view["off_c"].values())))))

    # The anomaly model counts only where its own rule fired (a part unusual for
    # several windows in a row), not for one window that dips below its threshold.
    scores_table = result["scores"]
    if len(scores_table):
        window = scores_table[(scores_table.index > at_s - LOOK_BACK_S) & (scores_table.index <= at_s)]
        flagged_parts = {clue.split(":")[0] for clue in window["clue"].dropna()}
        for part in flagged_parts:
            for code in ANOMALY_EVIDENCE[part]:
                scores[code][0] += ANOMALY_WEIGHT
                scores[code][1].append((ANOMALY_WEIGHT, f"anomaly model: {part}", float(window[f"{part} margin"].min())))
    return {code: (score, sorted(items, reverse=True)) for code, (score, items) in scores.items()}


def evidence_sentence(code, items, run, result, model, at_s):
    """One short sentence, with numbers, saying why this component is suspected."""
    if not items:
        return "No direct evidence for any component yet: the warning came from the anomaly model alone."
    residuals = result["residuals"]
    bands = model["residual"]["bands"]
    _, name, value = items[0]
    view = heat_balance_view(residuals, bands, at_s)
    if name.startswith("anomaly model"):
        part = name.split(": ")[1]
        clues = result["scores"]["clue"]
        clue = clues[(clues.index <= at_s)].dropna()
        feature = clue.iloc[-1].split(": ")[1] if len(clue) else "several signals"
        return (f"Only the anomaly model points here: the {part} has looked unlike any healthy window for at "
                f"least 30 s (furthest off: {feature}). No physics residual names this component yet.")

    if code in (1, 2, 3):
        tc = TC_NAMES[code]
        others = [TC_NAMES[n] for n in (1, 2, 3) if n != code]
        if name.endswith("jumpiness"):
            text = (f"{tc} jumps around the other two by {value:.1f} C (healthy: up to "
                    f"{bands[name][1]:.1f} C), while {others[0]} and {others[1]} stay steady.")
        else:
            gap = worst_recent(residuals[f"{tc} vs other thermocouples"], at_s)
            text = f"{tc} reads {gap:+.1f} C against the other two thermocouples, which agree with each other."
        if view["known"] and view["outside"][code] and not any(view["outside"][n] for n in (1, 2, 3) if n != code):
            text += (f" The heat balance (burner power and losses) agrees with {others[0]} and {others[1]}, "
                     f"not with {tc}: the sensor is wrong, not the zone.")
        return text
    if code == 4:
        return (f"Fan motor current is {value:+.2f} A above the fan law for this speed and air temperature "
                f"(healthy: within {bands['fan current vs fan law'][1]:.2f} A), with no change in the load.")
    if code == 5:
        dips = residuals["fan speed dips"]
        recent = dips[(dips.index > at_s - 300) & (dips.index <= at_s)]
        low = bands["fan speed dips"][0]
        count = int(((recent < low) & ~(recent.shift(1) < low)).sum())
        parts = []
        if count:
            parts.append(f"The fan speed dropped {count} times in the last 5 minutes (deepest {recent.min():.0f} rpm) "
                         f"while its command was steady: the VFD loses its supply for short moments.")
        if name == "burner firing vs command" or any(n == "burner firing vs command" for _, n, _ in items):
            below = worst_recent(residuals["burner firing vs command"], at_s)
            parts.append(f"The burner went out while the PLC wanted it ({below:.0f} % below its command). The PLC "
                         f"only allows the burner with the fan's run feedback on, and a line contactor that drops "
                         f"out removes that feedback for a moment.")
        return " ".join(parts)
    if code == 6:
        return (f"The damper is {value:+.1f} % away from where a healthy actuator would be "
                f"(healthy: within {bands['damper position vs actuator model'][1]:.1f} %).")
    if code == 7:
        left = latest(run.set_index("sim_time_s")["ChainConveyor/LeftSpeed"], at_s)
        return (f"The follower chain runs {value:.2f} % behind the master ({value / 100 * left:.2f} m/min at "
                f"{left:.1f} m/min; healthy: within {bands['chain follower vs master'][1]:.2f} %).")
    if code == 8:
        indexed = run.set_index("sim_time_s")
        command = latest(indexed["HeatingZone/BurnerFiringCommand"], at_s)
        feedback = latest(indexed["HeatingZone/BurnerFiringFeedback"], at_s)
        if name == "burner firing vs command" and value < 0:
            return (f"The burner fired {-value:.0f} % below the PLC's command while enabled: it went out, or the "
                    f"valve did not open. Check its permissives (fan run feedback) first.")
        text = f"The burner fires at {feedback:.0f} % while the PLC asks for {command:.0f} %."
        if view["all_agree"] or name == "zone vs heat balance":
            text += (" All three thermocouples agree with each other and with the heat balance: "
                     "the zone really is getting hotter.")
        return text
    return f"{name}: {value:.2f}"


def rank_components(run, result, model, at_s, top=3):
    """The top suspected components at one moment: up to `top`, only those with
    evidence (a technician should not be sent to check a part nothing points at).
    If nothing has evidence yet, the single best guess, marked as such.

    Output: list of dicts (code, component, score, evidence, check), best first.
    """
    scores = component_scores(result, model, at_s)
    order = sorted(scores, key=lambda code: (-scores[code][0], code))
    with_evidence = [code for code in order if scores[code][0] > 0]
    ranking = []
    for code in (with_evidence or order[:1])[:top]:
        score, items = scores[code]
        ranking.append({"code": code, "component": COMPONENT_NAMES[code], "score": round(score, 2),
                        "evidence": evidence_sentence(code, items, run, result, model, at_s),
                        "check": CHECKS[code]})
    return ranking


# --------------------------------------------------------------------------
# Time to trip
# --------------------------------------------------------------------------

def minutes_along_trend(series, at_s, limit, window_s=TREND_WINDOW_S):
    """Minutes until a straight line through the last window_s reaches the limit.

    Output: (minutes or None if it is not heading for the limit, value now on the line, slope per minute).
    """
    recent = series[(series.index > at_s - window_s) & (series.index <= at_s)].dropna()
    if len(recent) < 10:
        return None, np.nan, np.nan
    t_min = (recent.index.to_numpy() - at_s) / 60.0
    slope, now = np.polyfit(t_min, recent.to_numpy(), 1)
    if now >= limit:
        return 0.0, float(now), float(slope)
    if slope <= 0 or not np.isfinite(limit):
        return None, float(now), float(slope)
    return float((limit - now) / slope), float(now), float(slope)


def time_to_trip(run, result, code, at_s, bands=None):
    """Estimated minutes until the PLC trips, for the suspected component.

    Output: dict minutes (None when no estimate is possible), basis (plain text).
    """
    indexed = run.set_index("sim_time_s")
    if code in (1, 2, 3):
        tc = f"HeatingZone/T{code}"
        jumpiness = worst_recent(result["residuals"][f"T{code} jumpiness"], at_s)
        if bands is not None and exceedance(jumpiness, bands[f"T{code} jumpiness"]) > 0:
            return {"minutes": None, "basis": (f"T{code} is erratic: an open thermocouple reads the top of its range "
                                               f"and trips the over-temperature interlock at any moment.")}
        # A drifting sensor: the speed of the drift is the trend of its gap to the
        # other two (the zone itself moves too, the gap removes that), and the
        # distance to the trip is from its present reading.
        _, gap_c, drift_c_per_min = minutes_along_trend(result["residuals"][f"T{code} vs other thermocouples"],
                                                        at_s, np.inf)
        reading_c = latest(indexed[tc].rolling(10, min_periods=1).mean(), at_s)
        if not np.isfinite(drift_c_per_min) or drift_c_per_min <= 0:
            return {"minutes": None, "basis": f"T{code} is {gap_c:+.1f} C off the others but not drifting further"}
        minutes = max(settings.ZONE_OVERTEMP_TRIP_C - reading_c, 0.0) / drift_c_per_min
        return {"minutes": minutes, "basis": (f"T{code} drifts away from the others at {drift_c_per_min:+.2f} C/min "
                                              f"and reads {reading_c:.1f} C, {settings.ZONE_OVERTEMP_TRIP_C:.0f} C trips")}
    if code == 8:
        hottest = indexed[["HeatingZone/T1", "HeatingZone/T2", "HeatingZone/T3"]].max(axis=1)
        minutes, now, slope = minutes_along_trend(hottest.rolling(10, min_periods=1).mean(), at_s,
                                                  settings.ZONE_OVERTEMP_TRIP_C)
        return {"minutes": minutes, "basis": (f"hottest thermocouple trend {slope:+.2f} C/min from {now:.1f} C "
                                              f"towards the {settings.ZONE_OVERTEMP_TRIP_C:.0f} C trip")}
    if code == 4:
        limit_a = settings.FAN_MOTOR_RATED_CURRENT_A * settings.FAN_CURRENT_TRIP_PCT / 100.0
        minutes, now, slope = minutes_along_trend(indexed["Fan/MotorCurrent"].rolling(60, min_periods=1).mean(),
                                                  at_s, limit_a)
        return {"minutes": minutes, "basis": (f"fan current trend {slope:+.3f} A/min from {now:.2f} A towards the "
                                              f"{limit_a:.1f} A trip; a bearing that seizes can trip sooner")}
    if code == 7:
        gap = (indexed["ChainConveyor/LeftSpeed"] - indexed["ChainConveyor/RightSpeed"]).rolling(30, min_periods=1).mean()
        minutes, now, slope = minutes_along_trend(gap, at_s, settings.CHAIN_MISMATCH_TRIP_M_PER_MIN)
        return {"minutes": minutes, "basis": (f"chain gap trend {slope:+.3f} m/min per min from {now:.2f} m/min "
                                              f"towards the {settings.CHAIN_MISMATCH_TRIP_M_PER_MIN} m/min trip")}
    if code == 6:
        error = (indexed["ExhaustDamper/Command"] - indexed["ExhaustDamper/Position"]).abs()
        recent = error[error.index <= at_s]
        over = recent > settings.DAMPER_ERROR_TRIP_PCT
        if len(over) and over.iloc[-1]:
            since_s = at_s - (over[~over].index.max() if (~over).any() else over.index[0])
            left_s = max(settings.DAMPER_ERROR_TRIP_DELAY_S - since_s, 0.0)
            return {"minutes": left_s / 60.0,
                    "basis": (f"damper {recent.iloc[-1]:.1f} % from its command for {since_s:.0f} s; the PLC trips "
                              f"after {settings.DAMPER_ERROR_TRIP_DELAY_S:.0f} s above {settings.DAMPER_ERROR_TRIP_PCT:.0f} %")}
        return {"minutes": None, "basis": (f"damper within {settings.DAMPER_ERROR_TRIP_PCT:.0f} % of its command now; "
                                           f"it trips if it stays further away for {settings.DAMPER_ERROR_TRIP_DELAY_S:.0f} s")}
    if code == 5:
        return {"minutes": None, "basis": ("drop-outs are random: the next long one can trip the fan-not-at-speed "
                                           "interlock at any moment")}
    return {"minutes": None, "basis": "no trend to follow"}


# --------------------------------------------------------------------------
# Advice codes
# --------------------------------------------------------------------------

def warning_code(result, ranking, trip, at_s):
    """1 watch (only the anomaly model), 2 warning (a physics residual), 3 alarm (trip expected soon)."""
    flags = result["flags"]
    now = flags[flags.index <= at_s].tail(1)
    residual_flag = bool(len(now)) and bool(now.drop(columns="anomaly model").any(axis=1).iloc[0])
    if not residual_flag and ranking[0]["score"] < 1.0:
        return 1
    if trip["minutes"] is not None and trip["minutes"] <= ALARM_SOON_MIN:
        return 3
    if trip["minutes"] is None and "any moment" in trip["basis"]:
        return 3
    return 2


def advise(run, result, model, at_s):
    """Everything the Fault Detective says at one moment.

    Output: dict ranking, time_to_trip, warning_code, component (code), safe_action (code).
    """
    ranking = rank_components(run, result, model, at_s)
    top = ranking[0]["code"]
    trip = time_to_trip(run, result, top, at_s, model["residual"]["bands"])
    return {"at_s": at_s, "ranking": ranking, "time_to_trip": trip,
            "warning_code": warning_code(result, ranking, trip, at_s),
            "component": top, "safe_action": SAFE_ACTION_FOR[top]}
