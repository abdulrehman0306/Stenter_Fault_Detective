"""The Fault Detective's detection (physics residuals and Isolation Forest), without Docker.

These tests make runs with the twin directly, holding the machine in
production with fixed commands (as the PLC would in a steady state), and turn
them into the same PLC tag columns the detector reads from the OPC UA gateway.
The full evaluation against the real PLC is in detective/evaluate.py.
"""

import pandas as pd
import pytest

import settings
from detective.detector import detect, first_warning, fit
from detective.evaluate import TEST_FAULT_SEEDS, TEST_HEALTHY_SEEDS, TRAIN_SEEDS
from detective.residuals import compute_residuals, damper_model, fit_residual_model
from twin.machine import new_machine, step_machine

SAMPLE_S = 1.0


def production_run(seed, minutes, faults=None, chain_m_per_min=30.0, damper_move_at_s=None, firing_move_at_s=None):
    """The twin in steady production, as PLC tags, one row per simulated second.

    damper_move_at_s: when given, the damper command goes from 40 % to 60 % then.
    firing_move_at_s: when given, the burner firing command goes from 50 % to 40 % then.
    """
    state, commands, rng = new_machine(seed=seed, faults=faults)
    state.zone_temp_c = 180.0
    for i, offset in enumerate(settings.THERMOCOUPLE_POSITION_OFFSETS_C):
        state.thermocouple_tip_temps_c[i] = 180.0 + offset
    state.damper_pos_pct = 40.0
    commands.fan_run = True
    commands.fan_speed_cmd_pct = settings.FAN_OPERATING_SPEED_PCT
    commands.burner_enable = True
    commands.burner_firing_cmd_pct = 50.0
    commands.chain_run = True
    commands.chain_speed_cmd_m_per_min = chain_m_per_min
    commands.damper_cmd_pct = 40.0

    rows = []
    steps_per_sample = round(SAMPLE_S / settings.TIME_STEP_S)
    for _ in range(round(minutes * 60 / SAMPLE_S)):
        for _ in range(steps_per_sample):
            step_machine(state, commands, rng)
        if damper_move_at_s is not None and state.time_s >= damper_move_at_s:
            commands.damper_cmd_pct = 60.0
        if firing_move_at_s is not None and state.time_s >= firing_move_at_s:
            commands.burner_firing_cmd_pct = 40.0
        m = state.measured
        t = [m["zone_t1_c"], m["zone_t2_c"], m["zone_t3_c"]]
        rows.append({
            "sim_time_s": state.time_s,
            "Fan/SpeedFeedback": m["fan_speed_fb_rpm"], "Fan/MotorCurrent": m["fan_current_a"],
            "Fan/WindingTemperature": m["fan_winding_temp_c"], "Fan/RunningFeedback": bool(m["fan_running_fb"]),
            "Fan/RunCommand": commands.fan_run, "Fan/SpeedCommand": commands.fan_speed_cmd_pct,
            "HeatingZone/T1": t[0], "HeatingZone/T2": t[1], "HeatingZone/T3": t[2],
            "HeatingZone/ControlledTemperature": sum(t) / 3, "HeatingZone/BurnerOutput": commands.burner_firing_cmd_pct,
            "HeatingZone/BurnerFiringCommand": commands.burner_firing_cmd_pct,
            "HeatingZone/BurnerFiringFeedback": m["burner_firing_fb_pct"],
            "HeatingZone/BurnerEnable": commands.burner_enable,
            "ExhaustDamper/Position": m["damper_pos_pct"], "ExhaustDamper/Command": commands.damper_cmd_pct,
            "ChainConveyor/LeftSpeed": m["chain_left_m_per_min"], "ChainConveyor/RightSpeed": m["chain_right_m_per_min"],
            "ChainConveyor/RunCommand": commands.chain_run, "Machine/StateName": "RUNNING",
        })
    return pd.DataFrame(rows)


@pytest.fixture(scope="module")
def model():
    """Detector trained on healthy runs with seeds 1..4 (two chain speeds)."""
    healthy = [production_run(seed, 20, chain_m_per_min=speed, damper_move_at_s=move_s, firing_move_at_s=fire_s)
               for seed, speed, move_s, fire_s in
               [(1, 30.0, 300.0, None), (2, 35.0, None, 700.0), (3, 30.0, None, None), (4, 35.0, 500.0, 900.0)]]
    return fit(healthy)


def test_training_and_test_seeds_never_overlap():
    assert not set(TRAIN_SEEDS) & set(TEST_HEALTHY_SEEDS)
    assert not set(TRAIN_SEEDS) & set(TEST_FAULT_SEEDS)
    assert not set(TEST_HEALTHY_SEEDS) & set(TEST_FAULT_SEEDS)


def test_fan_law_learned_from_healthy_data_explains_the_current(model):
    run = production_run(11, 10)
    residual = compute_residuals(run, model["residual"])["fan current vs fan law"].dropna()
    assert residual.abs().max() < 0.3          # A, against about 16 A of current


def test_damper_model_moves_at_the_actuator_speed():
    run = pd.DataFrame({"sim_time_s": [0.0, 1.0, 2.0, 30.0],
                        "ExhaustDamper/Command": [25.0, 40.0, 40.0, 40.0],
                        "ExhaustDamper/Position": [25.0, 25.0, 25.0, 25.0]})
    assert list(damper_model(run, 1.5)) == pytest.approx([25.0, 26.5, 28.0, 40.0])


def test_no_warning_on_a_healthy_run_with_an_unseen_seed(model):
    result = detect(production_run(21, 20), model)
    assert result["episodes"] == []


def test_drift_is_named_on_the_drifting_sensor_only(model):
    run = production_run(22, 12, faults={"thermocouple_drift": (120.0, 1.0)})
    result = detect(run, model)
    first = first_warning(result)
    assert first is not None
    time_s, method, clue = first
    assert (method, clue) == ("physics residual", "T3 vs other thermocouples")
    # Warned long before T3 could reach the 210 C trip limit (it starts near 180 C, + 2 C per minute)
    assert time_s - 120.0 < 5 * 60
    flags = result["flags"]
    assert not flags["T1 vs other thermocouples"].any() and not flags["T2 vs other thermocouples"].any()


def test_chain_desync_is_seen_before_the_plc_limit(model):
    run = production_run(23, 10, faults={"chain_desync": (60.0, 1.0)})
    result = detect(run, model)
    first = first_warning(result)
    assert first is not None
    assert first[2] == "chain follower vs master" or first[2].startswith("unusual chain:")
    # The PLC trips at a 1.5 m/min gap; at the first warning the gap is still far smaller
    at_warning = run[run["sim_time_s"] <= first[0]].iloc[-1]
    assert at_warning["ChainConveyor/LeftSpeed"] - at_warning["ChainConveyor/RightSpeed"] < 0.75


def test_short_fan_speed_dips_are_counted_not_ignored(model):
    """Chatter gives dips of a second or two: too short for "5 samples in a row", so they are counted."""
    run = production_run(25, 14, faults={"contactor_chatter": (60.0, 1.0)})
    flags = detect(run, model)["flags"]["fan speed dips"]
    assert flags.any()
    # Counting warns before any single dip lasts 5 samples (when "in a row" would first see it)
    dips = compute_residuals(run, model["residual"])["fan speed dips"]
    low, _ = model["residual"]["bands"]["fan speed dips"]
    below = dips < low
    run_length = below.astype(int).groupby((~below).cumsum()).cumsum()
    first_long_dip_s = run_length[run_length >= 5].index.min() if (run_length >= 5).any() else float("inf")
    assert flags[flags].index[0] < first_long_dip_s


def test_detection_is_causal(model):
    """What the detector says at a moment must not change when later data arrives."""
    run = production_run(24, 12, faults={"thermocouple_drift": (300.0, 1.0)})
    full = detect(run, model)["flags"]
    part = detect(run.iloc[:400], model)["flags"]
    pd.testing.assert_frame_equal(full.loc[part.index], part)


def test_damper_speed_cannot_be_learned_without_damper_moves():
    with pytest.raises(ValueError):
        fit_residual_model([production_run(5, 5)])


def test_bands_come_only_from_the_training_runs():
    # 15 minutes: the heat balance needs its 10 minute horizon before it gives values
    quiet = [production_run(5, 15, damper_move_at_s=200.0)]
    model_a = fit_residual_model(quiet)
    model_b = fit_residual_model(quiet)
    assert model_a["bands"] == model_b["bands"]
