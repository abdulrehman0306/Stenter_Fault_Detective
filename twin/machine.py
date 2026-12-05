"""The whole dryer section: its true physical state, the actuator commands it
receives, and the sensor values it gives out (with measurement noise).

The twin plays the field devices. It does not decide anything. In Stage 1 a
stand-in sequence gives the commands; from Stage 2 on the PLC gives them.
"""

from dataclasses import dataclass, field

import numpy as np

import settings
from twin.conveyor import step_conveyor
from twin.fan import step_fan
from twin.faults import (FaultState, apply_sensor_faults, burner_valve_min_firing_pct, chain_follower_slip_pct,
                         damper_stick, new_fault_state, step_physical_faults)
from twin.heating_zone import step_burner, step_damper, step_thermocouples, step_zone_temperature
from twin.safety_relay import step_safety_relay


@dataclass
class Commands:
    """Actuator commands into the machine (later written by the PLC)."""
    fan_run: bool = False
    fan_speed_cmd_pct: float = 0.0          # % of 50 Hz
    burner_enable: bool = False
    burner_firing_cmd_pct: float = 0.0
    chain_run: bool = False
    chain_speed_cmd_m_per_min: float = 0.0
    damper_cmd_pct: float = 0.0


@dataclass
class MachineState:
    """The true physical state. Sensors see this plus noise."""
    time_s: float = 0.0

    # Fan
    vfd_freq_hz: float = 0.0
    fan_running: bool = False
    fan_speed_rpm: float = 0.0
    fan_load_torque_pct: float = 0.0
    fan_current_a: float = 0.0
    winding_temp_c: float = settings.MOTOR_AMBIENT_TEMP_C
    bearing_wear_pct: float = 0.0           # 0 = new bearing (grows only with the bearing wear fault)
    line_contactor_closed: bool = True      # supply to the fan VFD (drops out with contactor chatter)

    # Heating zone
    burner_firing_pct: float = 0.0
    zone_temp_c: float = settings.AMBIENT_TEMP_C
    thermocouple_tip_temps_c: list = field(
        default_factory=lambda: [settings.AMBIENT_TEMP_C + offset
                                 for offset in settings.THERMOCOUPLE_POSITION_OFFSETS_C])
    damper_pos_pct: float = 0.0

    # Chain conveyor
    chain_left_m_per_min: float = 0.0
    chain_right_m_per_min: float = 0.0
    chain_tension_kn: float = settings.CHAIN_PRETENSION_KN

    # Safety inputs (healthy: door closed, emergency stop released)
    door_closed: bool = True
    estop_released: bool = True
    safety_relay_ok: bool = True          # hardwired e-stop circuit (see safety_relay.py)
    safety_reset_pressed: bool = False

    # Latest sensor readings with noise, refreshed every step
    measured: dict = field(default_factory=dict)

    # Injected faults (simulated), see twin/faults.py
    faults: FaultState = field(default_factory=FaultState)


def new_machine(seed=settings.RANDOM_SEED, faults=None):
    """Create a cold, stopped machine and its noise generator.

    Inputs: seed, faults (dict fault name -> (start_s, severity); default
    settings.INJECTED_FAULTS, which is empty: a healthy machine).
    Output: (state, commands, rng). The noise generator has a fixed seed, so
    two runs with the same seed give exactly the same numbers.
    """
    state = MachineState()
    commands = Commands()
    rng = np.random.default_rng(seed)
    state.faults = new_fault_state(seed, faults)
    state.measured = measure_sensors(state, rng)
    return state, commands, rng


def step_machine(state, commands, rng, dt_s=settings.TIME_STEP_S):
    """Advance the whole machine by one time step and refresh the sensor values."""
    # The hardwired safety relay acts first and does not depend on any command.
    step_safety_relay(state)
    step_physical_faults(state, dt_s)

    # The fan VFD needs its supply (line contactor) and no safe torque off.
    fan_drive_powered = state.safety_relay_ok and state.line_contactor_closed
    step_fan(state, commands, state.zone_temp_c, dt_s, drive_enabled=fan_drive_powered)
    step_burner(state, commands, dt_s, gas_valve_powered=state.safety_relay_ok,
                stuck_min_pct=burner_valve_min_firing_pct(state))
    stick_band_pct, damper_rate_factor = damper_stick(state)
    step_damper(state, commands, dt_s, stick_band_pct, damper_rate_factor)
    step_conveyor(state, commands, dt_s, drives_enabled=state.safety_relay_ok,
                  follower_slip_pct=chain_follower_slip_pct(state))
    step_zone_temperature(state, dt_s)
    step_thermocouples(state, dt_s)
    state.time_s += dt_s

    # Noise is drawn every step, not only when someone reads the sensors.
    # That way the numbers do not depend on how often they are read.
    state.measured = measure_sensors(state, rng)
    apply_sensor_faults(state, dt_s)


# Analog sensors: (name, how to get the true value, noise standard deviation)
ANALOG_SENSORS = [
    ("fan_speed_fb_rpm", lambda s: s.fan_speed_rpm, settings.NOISE_FAN_SPEED_RPM),
    ("fan_current_a", lambda s: s.fan_current_a, settings.NOISE_FAN_CURRENT_A),
    ("fan_winding_temp_c", lambda s: s.winding_temp_c, settings.NOISE_WINDING_TEMP_C),
    ("zone_t1_c", lambda s: s.thermocouple_tip_temps_c[0], settings.NOISE_ZONE_TEMP_C),
    ("zone_t2_c", lambda s: s.thermocouple_tip_temps_c[1], settings.NOISE_ZONE_TEMP_C),
    ("zone_t3_c", lambda s: s.thermocouple_tip_temps_c[2], settings.NOISE_ZONE_TEMP_C),
    ("burner_firing_fb_pct", lambda s: s.burner_firing_pct, settings.NOISE_BURNER_FIRING_PCT),
    ("chain_left_m_per_min", lambda s: s.chain_left_m_per_min, settings.NOISE_CHAIN_SPEED_M_PER_MIN),
    ("chain_right_m_per_min", lambda s: s.chain_right_m_per_min, settings.NOISE_CHAIN_SPEED_M_PER_MIN),
    ("chain_tension_kn", lambda s: s.chain_tension_kn, settings.NOISE_CHAIN_TENSION_KN),
    ("damper_pos_pct", lambda s: s.damper_pos_pct, settings.NOISE_DAMPER_POS_PCT),
]

ZERO_WHEN_STOPPED = ("fan_speed_fb_rpm", "fan_current_a", "burner_firing_fb_pct",
                     "chain_left_m_per_min", "chain_right_m_per_min")


def measure_sensors(state, rng):
    """Sensor values as the field devices would report them.

    Output: dict of sensor name -> value. Analog values get Gaussian noise.
    Speeds and currents of a stopped device read exactly zero (an encoder or
    a current transformer gives no signal when nothing moves or flows).
    """
    noise = rng.standard_normal(len(ANALOG_SENSORS))
    measured = {}
    for i, (name, true_value, noise_sigma) in enumerate(ANALOG_SENSORS):
        value = true_value(state)
        if name in ZERO_WHEN_STOPPED and value == 0.0:
            measured[name] = 0.0
        else:
            measured[name] = value + noise_sigma * noise[i]

    # Digital inputs have no noise
    measured["fan_running_fb"] = state.fan_running
    measured["door_closed"] = state.door_closed
    measured["estop_released"] = state.estop_released
    measured["safety_relay_ok"] = state.safety_relay_ok
    return measured
