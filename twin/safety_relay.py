"""Hardwired emergency stop circuit with a safety relay.

On a real machine the emergency stop does not go through the PLC program.
The e-stop button opens a hardwired circuit, a safety relay drops out, and its
contacts cut the fan drive and both chain drives (the VFDs' safe torque off
inputs) and the burner's gas safety valve directly. This works even if the
PLC has stopped or crashed. The chain matters most for people: a running pin
chain is a crushing hazard.

The safety relay latches: after the e-stop is released it stays off until
someone presses the blue safety reset button. That way the machine cannot
come back on its own just because the button was pulled out again.

The PLC only reads the e-stop button and the relay status, for its machine
states and alarms.
"""


def step_safety_relay(state):
    """Update the safety relay from the e-stop button and the reset button.

    Input: state (MachineState, changed in place). Uses state.estop_released
    and state.safety_reset_pressed; sets state.safety_relay_ok.
    """
    if not state.estop_released:
        # E-stop pressed: relay drops out at once.
        state.safety_relay_ok = False
    elif state.safety_reset_pressed:
        # E-stop released and reset pressed: relay picks up again.
        state.safety_relay_ok = True

    # The reset button is a push button: it is only "pressed" for one step.
    state.safety_reset_pressed = False
