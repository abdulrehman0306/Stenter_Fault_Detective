"""Each injected (simulated) fault does what it should in the twin, and nothing else.

Most tests run the twin with fixed actuator commands, the way a frozen PLC
would leave them. Then a faulty run and a healthy run with the same seed have
the same physics and the same sensor noise, so any difference is the fault.
"""

import pytest

import settings
from twin.faults import FAULT_NAMES, inject_fault
from twin.machine import new_machine, step_machine

RATED_A = settings.FAN_MOTOR_RATED_CURRENT_A
DT_S = settings.TIME_STEP_S


def running_machine(faults=None, zone_temp_c=180.0, burner_pct=40.0):
    """Fan at operating speed, chain at 30 m/min, damper at 40 %, burner firing, zone hot."""
    state, commands, rng = new_machine(faults=faults)
    state.zone_temp_c = zone_temp_c
    for i, offset in enumerate(settings.THERMOCOUPLE_POSITION_OFFSETS_C):
        state.thermocouple_tip_temps_c[i] = zone_temp_c + offset
    state.damper_pos_pct = 40.0
    commands.fan_run = True
    commands.fan_speed_cmd_pct = settings.FAN_OPERATING_SPEED_PCT
    commands.burner_enable = True
    commands.burner_firing_cmd_pct = burner_pct
    commands.chain_run = True
    commands.chain_speed_cmd_m_per_min = settings.CHAIN_NOMINAL_SPEED_M_PER_MIN
    commands.damper_cmd_pct = 40.0
    return state, commands, rng


def record(state, commands, rng, seconds, names):
    """Step the machine and keep the named readings (plus time and some true values) every step."""
    rows = []
    for _ in range(round(seconds / DT_S)):
        step_machine(state, commands, rng)
        row = {name: state.measured[name] for name in names}
        row["time_s"] = state.time_s
        row["t3_tip_c"] = state.thermocouple_tip_temps_c[2]
        rows.append(row)
    return rows


def test_a_fault_that_has_not_started_changes_nothing():
    names = ["zone_t3_c", "fan_current_a", "fan_running_fb", "damper_pos_pct", "chain_right_m_per_min"]
    healthy = record(*running_machine(), 300.0, names)
    not_yet = {name: (10_000.0, 1.0) for name in FAULT_NAMES}
    severity_zero = {name: (0.0, 0.0) for name in FAULT_NAMES}
    assert record(*running_machine(not_yet), 300.0, names) == healthy
    assert record(*running_machine(severity_zero), 300.0, names) == healthy


def test_unknown_fault_name_is_refused():
    state, _, _ = new_machine()
    with pytest.raises(ValueError):
        inject_fault(state.faults, "flux_capacitor", 0.0, 1.0)


def test_same_seed_gives_the_same_faulty_run():
    faults = {"thermocouple_failure": (0.0, 1.0), "contactor_chatter": (0.0, 1.0)}
    names = ["zone_t3_c", "fan_running_fb", "fan_speed_fb_rpm"]
    assert record(*running_machine(faults), 600.0, names) == record(*running_machine(faults), 600.0, names)


# --------------------------------------------------------------------------
# Thermocouple failure (the real fault)
# --------------------------------------------------------------------------

def heating_from_cold(faults=None):
    """Fan on, burner at a fixed 60 %, from a cold zone: the sensor warms up slowly."""
    state, commands, rng = new_machine(faults=faults)
    commands.fan_run = True
    commands.fan_speed_cmd_pct = settings.FAN_OPERATING_SPEED_PCT
    commands.burner_enable = True
    commands.burner_firing_cmd_pct = 60.0
    commands.damper_cmd_pct = 25.0
    return state, commands, rng


def test_thermocouple_failure_correct_when_cold_erratic_when_warm_then_open():
    names = ["zone_t3_c"]
    healthy = record(*heating_from_cold(), 40 * 60.0, names)
    faulty = record(*heating_from_cold({"thermocouple_failure": (0.0, 1.0)}), 40 * 60.0, names)
    assert faulty[-1]["t3_tip_c"] > settings.TC_FAILURE_FULL_C        # the run gets hot enough

    cold = [(h, f) for h, f in zip(healthy, faulty) if f["t3_tip_c"] < settings.TC_FAILURE_ONSET_C]
    warm = [(h, f) for h, f in zip(healthy, faulty)
            if settings.TC_FAILURE_ONSET_C + 10 < f["t3_tip_c"] and f["zone_t3_c"] < settings.TC_BURNOUT_READING_C]

    # Cold: exactly the healthy reading.
    assert cold and all(h["zone_t3_c"] == f["zone_t3_c"] for h, f in cold)
    # Warm: the reading jumps away from the truth by several degrees.
    assert max(abs(f["zone_t3_c"] - h["zone_t3_c"]) for h, f in warm) > 5.0
    # Hot: the contact opens and the input card reads upscale burnout.
    opens = [f for f in faulty if f["zone_t3_c"] == settings.TC_BURNOUT_READING_C]
    assert opens
    assert min(f["t3_tip_c"] for f in opens) > settings.TC_FAILURE_ONSET_C


def test_thermocouple_failure_does_not_change_the_zone():
    healthy_state, commands, rng = heating_from_cold()
    faulty_state, faulty_commands, faulty_rng = heating_from_cold({"thermocouple_failure": (0.0, 1.0)})
    for _ in range(round(30 * 60 / DT_S)):
        step_machine(healthy_state, commands, rng)
        step_machine(faulty_state, faulty_commands, faulty_rng)
    assert faulty_state.zone_temp_c == healthy_state.zone_temp_c


# --------------------------------------------------------------------------
# Thermocouple drift
# --------------------------------------------------------------------------

def test_thermocouple_drift_moves_the_reading_at_its_rate():
    start_s, minutes = 60.0, 10.0
    healthy = record(*running_machine(), start_s + minutes * 60, ["zone_t3_c", "zone_t1_c"])
    drifting = record(*running_machine({"thermocouple_drift": (start_s, 1.0)}), start_s + minutes * 60,
                      ["zone_t3_c", "zone_t1_c"])
    assert drifting[-1]["zone_t3_c"] - healthy[-1]["zone_t3_c"] == pytest.approx(
        settings.TC_DRIFT_C_PER_MIN * minutes, abs=0.01)
    assert drifting[-1]["zone_t1_c"] == healthy[-1]["zone_t1_c"]        # the other sensors are fine


# --------------------------------------------------------------------------
# Bearing wear
# --------------------------------------------------------------------------

def test_bearing_wear_creeps_then_seizes():
    names = ["fan_current_a", "fan_winding_temp_c"]
    healthy = record(*running_machine(), settings.BEARING_WEAR_TIME_S, names)
    worn = record(*running_machine({"bearing_wear": (0.0, 1.0)}), settings.BEARING_WEAR_TIME_S, names)

    # Just before the end of life: current and winding temperature have crept up ...
    assert worn[-1]["fan_current_a"] > healthy[-1]["fan_current_a"] + 0.5
    assert worn[-1]["fan_winding_temp_c"] > healthy[-1]["fan_winding_temp_c"] + 5.0
    # ... but the current is still below the PLC's 110 % warning: no warning yet.
    assert max(row["fan_current_a"] for row in worn) < RATED_A * settings.FAN_CURRENT_WARNING_PCT / 100

    # Then the bearing seizes: the current passes the 125 % trip limit within seconds.
    # (Fault started so that the end of life comes after one minute, with the fan at speed.)
    state, commands, rng = running_machine({"bearing_wear": (60.0 - settings.BEARING_WEAR_TIME_S, 1.0)})
    before = record(state, commands, rng, 60.0, names)
    seizing = record(state, commands, rng, settings.BEARING_SEIZURE_TIME_S, names)
    assert before[-1]["fan_current_a"] < RATED_A
    assert max(row["fan_current_a"] for row in seizing) > RATED_A * settings.FAN_CURRENT_TRIP_PCT / 100


# --------------------------------------------------------------------------
# Contactor chatter
# --------------------------------------------------------------------------

def dropouts(rows):
    """Lengths (s) of the periods where the fan run feedback was missing."""
    lengths, current_s = [], 0.0
    for row in rows:
        if not row["fan_running_fb"]:
            current_s += DT_S
        elif current_s > 0.0:
            lengths.append(current_s)
            current_s = 0.0
    return lengths


def test_contactor_chatter_drops_the_feedback_more_and_longer_over_time():
    state, commands, rng = running_machine({"contactor_chatter": (0.0, 1.0)})
    early = record(state, commands, rng, 3 * 60.0, ["fan_running_fb", "fan_speed_fb_rpm"])
    record(state, commands, rng, 6 * 60.0, [])
    late = record(state, commands, rng, 3 * 60.0, ["fan_running_fb", "fan_speed_fb_rpm"])

    assert 0 < len(dropouts(early)) < len(dropouts(late))
    assert max(dropouts(early)) < settings.FAN_FEEDBACK_LOST_DELAY_S
    assert max(dropouts(late)) > max(dropouts(early))
    # The heavy wheel coasts during a drop-out and is caught again (flying restart),
    # so it never stops and runs at full speed most of the time.
    speeds_rpm = sorted(row["fan_speed_fb_rpm"] for row in late)
    assert speeds_rpm[0] > 500
    assert speeds_rpm[len(speeds_rpm) // 2] > 1300


# --------------------------------------------------------------------------
# Sticky damper
# --------------------------------------------------------------------------

def damper_after_move(faults):
    state, commands, rng = running_machine(faults)
    state.damper_pos_pct = 25.0
    commands.damper_cmd_pct = 25.0
    record(state, commands, rng, 10.0, [])
    commands.damper_cmd_pct = 40.0                 # heat-up -> production position
    record(state, commands, rng, 120.0, [])
    return state.damper_pos_pct


def test_sticky_damper_stops_short_of_its_command():
    assert damper_after_move(None) == pytest.approx(40.0)
    # Severity 1: a 15 % move is inside the 20 % stick band, the damper does not move at all.
    assert damper_after_move({"sticky_damper": (0.0, 1.0)}) == pytest.approx(25.0)
    # Severity 0.4: stick band 8 %, the damper stops 8 % short.
    assert damper_after_move({"sticky_damper": (0.0, 0.4)}) == pytest.approx(32.0, abs=0.1)


# --------------------------------------------------------------------------
# Chain desynchronisation
# --------------------------------------------------------------------------

def test_chain_desync_grows_at_its_rate():
    minutes = 8.0
    state, commands, rng = running_machine({"chain_desync": (0.0, 1.0)})
    record(state, commands, rng, minutes * 60, [])
    slip_pct = settings.CHAIN_FOLLOWER_SLIP_PCT_PER_MIN * minutes
    expected_gap = state.chain_left_m_per_min * (slip_pct - settings.CHAIN_RIGHT_FOLLOWER_ERROR_PCT) / 100
    assert state.chain_left_m_per_min - state.chain_right_m_per_min == pytest.approx(expected_gap, rel=0.01)


# --------------------------------------------------------------------------
# Burner gas valve stuck open
# --------------------------------------------------------------------------

def test_stuck_burner_valve_overheats_the_zone_and_all_thermocouples_agree():
    # The PLC would turn the burner down to 20 %; the valve does not close below 70 %.
    state, commands, rng = running_machine({"burner_valve_stuck": (0.0, 1.0)}, burner_pct=20.0)
    rows = record(state, commands, rng, 15 * 60.0, ["burner_firing_fb_pct", "zone_t1_c", "zone_t2_c", "zone_t3_c"])
    assert rows[-1]["burner_firing_fb_pct"] == pytest.approx(settings.BURNER_VALVE_STUCK_PCT, abs=1.0)
    assert state.zone_temp_c > 195.0                   # a real over-temperature, not a sensor error
    last = rows[-1]
    temps = [last["zone_t1_c"], last["zone_t2_c"], last["zone_t3_c"]]
    assert max(temps) - min(temps) < 3.0


def test_safety_valve_still_shuts_a_stuck_burner_off():
    state, commands, rng = running_machine({"burner_valve_stuck": (0.0, 1.0)}, burner_pct=20.0)
    record(state, commands, rng, 60.0, [])
    commands.burner_enable = False                     # the PLC removes the burner permission
    record(state, commands, rng, 1.0, [])
    assert state.burner_firing_pct == 0.0


def test_fault_register_count_matches_the_fault_list():
    from twin import field_io
    assert field_io.SIM_FAULT_COUNT == len(FAULT_NAMES)
