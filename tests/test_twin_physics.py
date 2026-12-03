"""Checks of the twin physics against hand calculations."""

import math

import pytest

import settings
from twin.fan import air_density_ratio, fan_air_power_kw, fan_load_torque_pct, motor_current_a
from twin.heating_zone import zone_heat_flows_kw
from twin.machine import new_machine, step_machine


def test_hot_air_is_thinner():
    assert air_density_ratio(settings.AMBIENT_TEMP_C) == pytest.approx(1.0)
    # 298 K / 453 K
    assert air_density_ratio(180.0) == pytest.approx(0.658, abs=0.001)


def test_fan_torque_grows_with_speed_squared():
    full = fan_load_torque_pct(100.0, 1.0)
    half = fan_load_torque_pct(50.0, 1.0)
    assert half == pytest.approx(full / 4)
    # 13 kW of a 15 kW motor at full speed in cold air
    assert full == pytest.approx(100 * 13.0 / 15.0)


def test_motor_current_at_no_load_and_rated_torque():
    assert motor_current_a(0.0) == pytest.approx(settings.FAN_MOTOR_NO_LOAD_CURRENT_A)
    assert motor_current_a(100.0) == pytest.approx(settings.FAN_MOTOR_RATED_CURRENT_A)


def run_steady(state, commands, rng, seconds):
    for _ in range(round(seconds / settings.TIME_STEP_S)):
        step_machine(state, commands, rng)


def test_zone_cools_down_with_the_expected_time_constant():
    """Burner and fan off, damper fully open: the zone should cool like
    T(t) = T_ambient + (T_start - T_ambient) * exp(-t / tau), tau = C / G."""
    state, commands, rng = new_machine()
    start_temp_c = 180.0
    state.zone_temp_c = start_temp_c
    state.damper_pos_pct = 100.0
    commands.damper_cmd_pct = 100.0

    loss_kw_per_k = (settings.EXHAUST_MAX_FLOW_KG_PER_S * settings.AIR_SPECIFIC_HEAT_KJ_PER_KG_K
                     + settings.ZONE_WALL_LOSS_KW_PER_K)
    tau_s = settings.ZONE_HEAT_CAPACITY_KJ_PER_K / loss_kw_per_k

    run_steady(state, commands, rng, 1200.0)
    expected_c = settings.AMBIENT_TEMP_C + (start_temp_c - settings.AMBIENT_TEMP_C) * math.exp(-1200.0 / tau_s)
    assert state.zone_temp_c == pytest.approx(expected_c, abs=0.5)


def test_heat_balance_at_steady_state():
    """At a fixed firing the zone settles where heat in equals heat out.
    Start the zone at the hand-calculated balance temperature and check it stays there."""
    state, commands, rng = new_machine()
    commands.fan_run = True
    commands.fan_speed_cmd_pct = settings.FAN_OPERATING_SPEED_PCT
    commands.burner_enable = True
    commands.burner_firing_cmd_pct = 40.0
    commands.damper_cmd_pct = 40.0
    state.damper_pos_pct = 40.0
    state.burner_firing_pct = 40.0

    # Let the fan get to speed first (it only takes seconds) with the zone held hot.
    state.zone_temp_c = 150.0
    run_steady(state, commands, rng, 60.0)

    # Balance temperature: burner + fan heat = (exhaust + wall) loss per K * (T - ambient).
    # Fan heat depends on air density, so repeat the calculation a few times until it settles.
    loss_kw_per_k = (0.4 * settings.EXHAUST_MAX_FLOW_KG_PER_S * settings.AIR_SPECIFIC_HEAT_KJ_PER_KG_K
                     + settings.ZONE_WALL_LOSS_KW_PER_K)
    balance_temp_c = 150.0
    for _ in range(20):
        state.zone_temp_c = balance_temp_c
        fan_kw = fan_air_power_kw_at(state, balance_temp_c)
        balance_temp_c = settings.AMBIENT_TEMP_C + (0.4 * settings.BURNER_MAX_POWER_KW + fan_kw) / loss_kw_per_k

    state.zone_temp_c = balance_temp_c
    run_steady(state, commands, rng, 600.0)
    assert state.zone_temp_c == pytest.approx(balance_temp_c, abs=0.3)

    flows = zone_heat_flows_kw(state)
    heat_in = flows["burner_kw"] + flows["fan_kw"]
    heat_out = flows["exhaust_kw"] + flows["wall_kw"] + flows["fabric_kw"]
    assert heat_in == pytest.approx(heat_out, rel=0.01)


def fan_air_power_kw_at(state, zone_temp_c):
    """Fan power into the air at the fan's present speed for a given air temperature."""
    speed_pct = 100.0 * state.vfd_freq_hz / settings.FAN_MOTOR_RATED_FREQ_HZ
    state.fan_load_torque_pct = fan_load_torque_pct(speed_pct, air_density_ratio(zone_temp_c))
    return fan_air_power_kw(state)


def test_twin_gives_no_heat_without_burner_and_fan():
    state, commands, rng = new_machine()
    run_steady(state, commands, rng, 60.0)
    assert state.zone_temp_c == pytest.approx(settings.AMBIENT_TEMP_C)
    assert state.fan_current_a == 0.0
