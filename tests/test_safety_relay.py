"""The hardwired e-stop circuit works on its own, without any help from the PLC."""

import settings
from twin.machine import new_machine, step_machine


def run_for(state, commands, rng, seconds):
    for _ in range(round(seconds / settings.TIME_STEP_S)):
        step_machine(state, commands, rng)


def machine_running_hot():
    """Fan at speed, burner firing, chain running: the outputs a PLC would leave on if it froze."""
    state, commands, rng = new_machine()
    state.zone_temp_c = 180.0
    commands.fan_run = True
    commands.fan_speed_cmd_pct = settings.FAN_OPERATING_SPEED_PCT
    commands.burner_enable = True
    commands.burner_firing_cmd_pct = 50.0
    commands.chain_run = True
    commands.chain_speed_cmd_m_per_min = 30.0
    run_for(state, commands, rng, 60.0)
    assert state.fan_running and state.burner_firing_pct > 40.0
    return state, commands, rng


def test_estop_cuts_fan_and_burner_even_with_plc_outputs_frozen_on():
    """The PLC program is stopped: its outputs stay on. The e-stop must still cut
    the fan, the chain and the burner."""
    state, commands, rng = machine_running_hot()
    speed_before_rpm = state.fan_speed_rpm

    state.estop_released = False           # someone presses the e-stop
    run_for(state, commands, rng, 0.2)

    # The commands are still "on" (nobody changed them) ...
    assert commands.fan_run and commands.burner_enable
    # ... but the safety relay has cut the drive and the gas valve.
    assert not state.safety_relay_ok
    assert not state.fan_running
    assert state.fan_current_a == 0.0
    assert state.burner_firing_pct == 0.0

    # The chains are no longer driven and stop within about two seconds.
    run_for(state, commands, rng, 2.0)
    assert state.chain_left_m_per_min == 0.0 and state.chain_right_m_per_min == 0.0

    # The heavy fan wheel coasts down; it does not stop at once.
    assert 0.0 < state.fan_speed_rpm < speed_before_rpm
    run_for(state, commands, rng, 600.0)
    assert state.fan_speed_rpm == 0.0


def test_relay_stays_off_until_reset_after_release():
    state, commands, rng = machine_running_hot()
    state.estop_released = False
    run_for(state, commands, rng, 1.0)

    # Pulling the button out again is not enough.
    state.estop_released = True
    run_for(state, commands, rng, 5.0)
    assert not state.safety_relay_ok
    assert not state.fan_running

    # Only the safety reset button brings the relay back.
    state.safety_reset_pressed = True
    run_for(state, commands, rng, 5.0)
    assert state.safety_relay_ok
    assert state.fan_running


def test_wheel_keeps_coasting_after_the_safety_reset():
    """Resetting the relay gives the drive its power back, but without a run
    command the turning wheel must keep coasting, not stop at once."""
    state, commands, rng = machine_running_hot()
    state.estop_released = False
    run_for(state, commands, rng, 10.0)
    commands.fan_run = False               # the PLC has dropped its run command
    commands.burner_enable = False
    state.estop_released = True
    state.safety_reset_pressed = True
    run_for(state, commands, rng, 0.5)
    speed_after_reset_rpm = state.fan_speed_rpm
    assert speed_after_reset_rpm > 300
    run_for(state, commands, rng, 5.0)
    assert 0.0 < state.fan_speed_rpm < speed_after_reset_rpm


def test_flying_restart_catches_the_turning_wheel():
    state, commands, rng = machine_running_hot()
    state.estop_released = False
    run_for(state, commands, rng, 10.0)
    state.estop_released = True
    state.safety_reset_pressed = True      # run command is still on
    run_for(state, commands, rng, 0.2)
    assert state.fan_running
    assert state.fan_speed_rpm > 300       # no drop to zero


def test_reset_does_nothing_while_estop_is_still_pressed():
    state, commands, rng = machine_running_hot()
    state.estop_released = False
    run_for(state, commands, rng, 1.0)
    state.safety_reset_pressed = True
    run_for(state, commands, rng, 1.0)
    assert not state.safety_relay_ok


def test_relay_status_is_reported_to_the_plc():
    state, commands, rng = machine_running_hot()
    assert state.measured["safety_relay_ok"] and state.measured["estop_released"]
    state.estop_released = False
    run_for(state, commands, rng, 0.2)
    assert not state.measured["safety_relay_ok"]
    assert not state.measured["estop_released"]
