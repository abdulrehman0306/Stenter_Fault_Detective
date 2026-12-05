"""Injected faults for the twin. All of them are simulated.

Seven faults, each with a start time (simulated seconds) and a severity (0 to 1):

  thermocouple_failure  the real fault: a bad contact in the hot junction of
                        one thermocouple. Correct when cold, erratic as it
                        warms up, then short open circuits that the input card
                        reads as the top of its range (upscale burnout).
  thermocouple_drift    one thermocouple slowly reads higher than the truth.
  bearing_wear          fan motor bearing friction grows slowly, so current and
                        winding temperature creep up, until the bearing seizes.
  contactor_chatter     the line contactor of the fan VFD drops out for short
                        moments, more often and longer as time goes on.
  sticky_damper         the damper linkage sticks: the damper stops short of
                        its command and moves slowly.
  chain_desync          the follower chain slowly falls behind the master.
  burner_valve_stuck    the burner's modulating gas valve sticks open, so the
                        zone really overheats (added in Stage 6, to have a real
                        over-temperature next to the thermocouple faults).

A fault changes either the physics (bearing, contactor, damper, chain, burner) or
only what a sensor reports (both thermocouple faults: the zone itself is fine).

The faults draw their random numbers from their own generator, so the sensor
noise of a faulty run is the same as in the healthy run with the same seed.
"""

from dataclasses import dataclass, field

import numpy as np

import settings

FAULT_NAMES = (
    "thermocouple_failure",
    "thermocouple_drift",
    "bearing_wear",
    "contactor_chatter",
    "sticky_damper",
    "chain_desync",
    "burner_valve_stuck",
)


@dataclass
class FaultState:
    """Which faults are injected, and what the random ones are doing right now."""
    injected: dict = field(default_factory=dict)     # name -> (start_s, severity)
    rng: np.random.Generator = None

    # Thermocouple failure
    tc_erratic_error_c: float = 0.0     # present wrong offset of the erratic reading
    tc_erratic_hold_s: float = 0.0      # how long until it jumps to a new value
    tc_open_left_s: float = 0.0         # > 0 while the junction is open

    # Contactor chatter
    contactor_open_left_s: float = 0.0  # > 0 while the line contactor is dropped out


def new_fault_state(seed=settings.RANDOM_SEED, injected=None):
    """Fault state with its own random generator.

    Inputs: seed (the run's seed), injected (dict name -> (start_s, severity),
    default settings.INJECTED_FAULTS).
    """
    faults = FaultState(rng=np.random.default_rng(seed + settings.FAULT_RANDOM_SEED_OFFSET))
    for name, (start_s, severity) in (settings.INJECTED_FAULTS if injected is None else injected).items():
        inject_fault(faults, name, start_s, severity)
    return faults


def inject_fault(faults, name, start_s, severity):
    """Switch a fault on: it starts at start_s (simulated s) with this severity (0..1)."""
    if name not in FAULT_NAMES:
        raise ValueError(f"unknown fault {name!r}, known: {', '.join(FAULT_NAMES)}")
    faults.injected[name] = (float(start_s), max(0.0, min(1.0, float(severity))))


def remove_fault(faults, name):
    """Switch a fault off again (the machine is repaired at once)."""
    faults.injected.pop(name, None)


def fault_progress(faults, name, time_s):
    """How far a fault has come.

    Output: (seconds since it started, severity), or None if the fault is not
    injected, has not started yet, or has severity 0.
    """
    if name not in faults.injected:
        return None
    start_s, severity = faults.injected[name]
    if time_s < start_s or severity <= 0.0:
        return None
    return time_s - start_s, severity


def active_fault_names(faults, time_s):
    """Names of the faults that have started (for logging, never for the PLC)."""
    return [name for name in FAULT_NAMES if fault_progress(faults, name, time_s) is not None]


# --------------------------------------------------------------------------
# Faults in the physics (called before the physics step)
# --------------------------------------------------------------------------

def step_physical_faults(state, dt_s):
    """Update bearing wear and the line contactor. Changes state in place."""
    faults = state.faults

    # Bearing wear: grows evenly with time; friction grows with wear squared
    # (see bearing_friction_torque_pct). After the end of life the bearing seizes.
    progress = fault_progress(faults, "bearing_wear", state.time_s)
    if progress is None:
        state.bearing_wear_pct = 0.0
    else:
        elapsed_s, severity = progress
        end_of_life_s = settings.BEARING_WEAR_TIME_S / severity
        if elapsed_s < end_of_life_s:
            state.bearing_wear_pct = 100.0 * elapsed_s / end_of_life_s
        else:
            seizing_s = elapsed_s - end_of_life_s
            state.bearing_wear_pct = 100.0 + 100.0 * min(1.0, seizing_s / settings.BEARING_SEIZURE_TIME_S)

    # Contactor chatter: random drop-outs, more often and longer as it gets worse.
    progress = fault_progress(faults, "contactor_chatter", state.time_s)
    if faults.contactor_open_left_s > 0.0:
        faults.contactor_open_left_s -= dt_s
    elif progress is not None:
        elapsed_s, severity = progress
        worse = min(1.0, severity * elapsed_s / settings.CHATTER_DEVELOP_TIME_S)   # 0 .. 1
        rate_min, rate_max = settings.CHATTER_DROPOUTS_PER_MIN
        dropouts_per_s = (rate_min + (rate_max - rate_min) * worse) / 60.0
        if faults.rng.random() < dropouts_per_s * dt_s:
            shortest_s, longest_s = settings.CHATTER_DROPOUT_S
            longest_now_s = shortest_s + (longest_s - shortest_s) * worse
            faults.contactor_open_left_s = faults.rng.uniform(shortest_s, longest_now_s)
    state.line_contactor_closed = faults.contactor_open_left_s <= 0.0


def damper_stick(state):
    """Stick band (%) and speed factor of the damper actuator right now."""
    progress = fault_progress(state.faults, "sticky_damper", state.time_s)
    if progress is None:
        return 0.0, 1.0
    _, severity = progress
    return (settings.DAMPER_STICK_BAND_PCT * severity,
            1.0 - settings.DAMPER_STICK_SLOWDOWN * severity)


def chain_follower_slip_pct(state):
    """How far (in %) the follower chain has fallen behind the master."""
    progress = fault_progress(state.faults, "chain_desync", state.time_s)
    if progress is None:
        return 0.0
    elapsed_s, severity = progress
    return severity * settings.CHAIN_FOLLOWER_SLIP_PCT_PER_MIN * elapsed_s / 60.0


def burner_valve_min_firing_pct(state):
    """Lowest firing (%) the stuck gas valve still gives; 0 for a healthy valve."""
    progress = fault_progress(state.faults, "burner_valve_stuck", state.time_s)
    if progress is None:
        return 0.0
    _, severity = progress
    return settings.BURNER_VALVE_STUCK_PCT * severity


# --------------------------------------------------------------------------
# Faults in a sensor (called after the sensors are read)
# --------------------------------------------------------------------------

def apply_sensor_faults(state, dt_s):
    """Change the faulty thermocouple's reading in state.measured. The zone is not affected."""
    faults = state.faults
    name = settings.FAULTY_THERMOCOUPLE

    # Drift: the reading moves away from the truth at a steady rate.
    progress = fault_progress(faults, "thermocouple_drift", state.time_s)
    if progress is not None:
        elapsed_s, severity = progress
        state.measured[name] += severity * settings.TC_DRIFT_C_PER_MIN * elapsed_s / 60.0

    # Failure: depends on how warm the sensor itself is.
    progress = fault_progress(faults, "thermocouple_failure", state.time_s)
    if progress is None:
        faults.tc_open_left_s = 0.0
        faults.tc_erratic_error_c = 0.0
        return
    _, severity = progress
    sensor_temp_c = state.thermocouple_tip_temps_c[settings.FAULTY_THERMOCOUPLE_INDEX]
    span_c = settings.TC_FAILURE_FULL_C - settings.TC_FAILURE_ONSET_C
    warm = min(1.0, max(0.0, (sensor_temp_c - settings.TC_FAILURE_ONSET_C) / span_c))   # 0 .. 1

    # Erratic: a wrong offset that holds for a moment, then jumps to a new one.
    # The hotter the junction, the bigger the jumps (the contact gets worse as
    # the metal expands).
    faults.tc_erratic_hold_s -= dt_s
    if faults.tc_erratic_hold_s <= 0.0:
        faults.tc_erratic_hold_s = faults.rng.exponential(settings.TC_FAILURE_ERRATIC_HOLD_S)
        faults.tc_erratic_error_c = faults.rng.normal(0.0, settings.TC_FAILURE_ERRATIC_SD_C * warm * severity)

    # Open circuit: near full temperature the contact opens for short moments.
    if faults.tc_open_left_s > 0.0:
        faults.tc_open_left_s -= dt_s
    else:
        open_level = max(0.0, (warm - settings.TC_FAILURE_OPEN_FROM_LEVEL)
                         / (1.0 - settings.TC_FAILURE_OPEN_FROM_LEVEL))
        opens_per_s = severity * settings.TC_FAILURE_OPENS_PER_MIN / 60.0 * open_level
        if faults.rng.random() < opens_per_s * dt_s:
            faults.tc_open_left_s = faults.rng.uniform(*settings.TC_FAILURE_OPEN_S)

    if faults.tc_open_left_s > 0.0:
        # Open circuit: the input card's burnout detection drives the reading upscale.
        state.measured[name] = settings.TC_BURNOUT_READING_C
    else:
        state.measured[name] += faults.tc_erratic_error_c
