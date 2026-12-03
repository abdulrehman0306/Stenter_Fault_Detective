"""Checks of one full healthy run: start-up, production and cool-down."""

import pandas as pd
import pytest

import settings
from twin.run_healthy import run_healthy

THERMOCOUPLES = ["zone_t1_c", "zone_t2_c", "zone_t3_c"]


@pytest.fixture(scope="module")
def run():
    return run_healthy()


def phase_start_s(run, phase):
    return run.loc[run["phase"] == phase, "time_s"].iloc[0]


def test_thermocouples_agree_within_the_healthy_band(run):
    # Compare short averages, not single noisy samples (one row per second)
    window_rows = round(settings.THERMOCOUPLE_COMPARE_WINDOW_S / settings.RECORD_INTERVAL_S)
    averaged = run[THERMOCOUPLES].rolling(window_rows).mean().dropna()
    spread_c = averaged.max(axis=1) - averaged.min(axis=1)
    assert spread_c.max() < settings.THERMOCOUPLE_HEALTHY_BAND_C


def test_heat_up_takes_a_realistic_time(run):
    heat_up_min = (phase_start_s(run, "production") - phase_start_s(run, "heat_up")) / 60
    assert 12 < heat_up_min < 30


def test_zone_holds_set_point_in_production(run):
    # Skip the first 3 minutes after fabric starts and after the speed change,
    # where the controller is still catching the new load.
    settled = run[(run["phase"] == "production")
                  & (run["time_s"] > phase_start_s(run, "production") + 180)
                  & ~run["time_s"].between(settings.RUN_SPEED_CHANGE_AT_S,
                                           settings.RUN_SPEED_CHANGE_AT_S + 180)]
    zone_mean_c = settled[THERMOCOUPLES].mean(axis=1)
    assert (zone_mean_c - settings.ZONE_SETPOINT_C).abs().max() < 3.0


def test_healthy_run_stays_below_every_trip_and_warning(run):
    assert run[THERMOCOUPLES].max().max() < settings.ZONE_OVERTEMP_TRIP_C
    warning_a = settings.FAN_MOTOR_RATED_CURRENT_A * settings.FAN_CURRENT_WARNING_PCT / 100
    assert run["fan_current_a"].max() < warning_a


def test_fan_reaches_speed_after_the_ramp_time(run):
    start_s = phase_start_s(run, "fan_start")
    target_rpm = 0.98 * settings.FAN_MOTOR_SYNC_SPEED_RPM * settings.FAN_OPERATING_SPEED_PCT / 100
    at_speed_s = run.loc[run["fan_speed_fb_rpm"] >= target_rpm, "time_s"].iloc[0]
    ramp_s = settings.FAN_RAMP_TIME_S * settings.FAN_OPERATING_SPEED_PCT / 100   # 27 s to 45 Hz
    assert at_speed_s - start_s == pytest.approx(ramp_s, abs=2.0)


def test_fan_current_falls_as_the_air_heats_up(run):
    """Same fan speed, thinner air: less torque, less current."""
    fan_at_speed = run[run["phase"].isin(["heat_up", "production"])]
    cold_a = fan_at_speed.iloc[30:90]["fan_current_a"].mean()            # first minute at speed
    hot_a = run[run["phase"] == "production"]["fan_current_a"].mean()
    assert hot_a < 0.85 * cold_a


def test_chain_speeds_agree_when_healthy(run):
    difference = (run["chain_left_m_per_min"] - run["chain_right_m_per_min"]).abs()
    assert difference.max() < 0.5


def test_damper_moves_at_actuator_speed(run):
    start_s = phase_start_s(run, "fan_start")
    reached_s = run.loc[run["damper_pos_pct"] >= settings.RUN_HEATUP_DAMPER_PCT - 1, "time_s"].iloc[0]
    expected_s = (settings.RUN_HEATUP_DAMPER_PCT - 1) / settings.DAMPER_RATE_PCT_PER_S
    assert reached_s - start_s == pytest.approx(expected_s, abs=2.0)


def test_zone_cools_down_after_the_burner_stops(run):
    stop_s = phase_start_s(run, "cool_down")
    temp_at_stop = run.loc[run["time_s"] == stop_s, "true_zone_temp_c"].iloc[0]
    temp_10_min_later = run.loc[run["time_s"] == stop_s + 600, "true_zone_temp_c"].iloc[0]
    assert temp_10_min_later < temp_at_stop - 30
    assert run["phase"].iloc[-1] == "stopped"


def test_every_analog_sensor_has_noise(run):
    steady = run[(run["phase"] == "production") & (run["time_s"] > settings.RUN_STOP_AT_S - 300)]
    analog = ["fan_speed_fb_rpm", "fan_current_a", "fan_winding_temp_c", *THERMOCOUPLES,
              "burner_firing_fb_pct", "chain_left_m_per_min", "chain_right_m_per_min",
              "chain_tension_kn", "damper_pos_pct"]
    for name in analog:
        # Readings change from second to second even where the true value hardly moves
        assert steady[name].diff().std() > 0.01, name


def test_same_seed_gives_the_same_run():
    first = run_healthy(seed=42, duration_s=600)
    second = run_healthy(seed=42, duration_s=600)
    pd.testing.assert_frame_equal(first, second)


def test_different_seed_gives_different_noise():
    first = run_healthy(seed=42, duration_s=600)
    other = run_healthy(seed=7, duration_s=600)
    assert not first["zone_t1_c"].equals(other["zone_t1_c"])
