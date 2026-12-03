"""Circulation fan: induction motor on a VFD driving a centrifugal fan wheel.

The physics in plain words:
- The VFD does not jump to the set frequency. It ramps, like a real drive.
- A centrifugal fan needs torque that grows with speed squared (fan law) and
  with air density. Hot air is thinner, so the fan needs less torque when hot.
- Speeding up the heavy fan wheel needs extra torque (inertia).
- Motor current has a fixed magnetising part and a part that grows with torque.
- Winding temperature follows the motor losses slowly (about half an hour).
"""

import math

import settings


def air_density_ratio(air_temp_c):
    """Density of the air in the zone compared with air at ambient temperature.

    Input: air_temp_c in C. Output: ratio (1.0 at ambient, about 0.66 at 180 C).
    Air density is inversely proportional to absolute temperature (ideal gas).
    """
    return (settings.AMBIENT_TEMP_C + 273.15) / (air_temp_c + 273.15)


def fan_load_torque_pct(speed_pct, density_ratio):
    """Torque the fan wheel needs, in % of rated motor torque.

    Inputs: speed_pct (% of 50 Hz speed), density_ratio (see air_density_ratio).
    Torque grows with speed squared and with air density.
    """
    # At full speed and ambient air the fan needs 13 kW of the motor's 15 kW,
    # so the torque at full speed cold is 13/15 of rated torque.
    full_speed_cold_torque_pct = (100.0 * settings.FAN_SHAFT_POWER_FULL_SPEED_COLD_KW
                                  / settings.FAN_MOTOR_RATED_POWER_KW)
    return full_speed_cold_torque_pct * density_ratio * (speed_pct / 100.0) ** 2


def bearing_friction_torque_pct(bearing_wear_pct):
    """Bearing friction torque in % of rated torque.

    Input: bearing_wear_pct: 0 = new, 100 = end of life, 100 to 200 = seizing,
    200 = seized (see the bearing wear fault in twin/faults.py).
    A worn bearing adds friction, which means more current and more heat.
    Friction grows slowly at first and faster near the end of life; once the
    bearing seizes, friction shoots up within seconds.
    """
    wear = max(0.0, bearing_wear_pct)
    worn_extra_pct = settings.BEARING_FRICTION_WORN_EXTRA_PCT
    if wear <= 100.0:
        return settings.BEARING_FRICTION_NEW_PCT + worn_extra_pct * (wear / 100.0) ** 2
    seized_fraction = min(1.0, (wear - 100.0) / 100.0)
    end_of_life_pct = settings.BEARING_FRICTION_NEW_PCT + worn_extra_pct
    return end_of_life_pct + (settings.BEARING_FRICTION_SEIZED_PCT - end_of_life_pct) * seized_fraction


def motor_current_a(total_torque_pct):
    """Motor current in A for a given torque (motor running on the VFD).

    The magnetising current is roughly constant (the VFD keeps V/f constant).
    The torque-producing current is proportional to torque. The two are at
    90 degrees to each other, so they add like the sides of a right triangle.
    """
    rated_current = settings.FAN_MOTOR_RATED_CURRENT_A
    magnetising_current = settings.FAN_MOTOR_NO_LOAD_CURRENT_A
    torque_current_at_rated = math.sqrt(rated_current ** 2 - magnetising_current ** 2)
    torque_current = torque_current_at_rated * total_torque_pct / 100.0
    return math.sqrt(magnetising_current ** 2 + torque_current ** 2)


def step_fan(state, commands, zone_temp_c, dt_s, drive_enabled=True):
    """Advance the fan by one time step.

    Inputs: state (MachineState, changed in place), commands (Commands),
    zone_temp_c (true air temperature the fan moves), dt_s (time step in s),
    drive_enabled (False when the safety relay has cut the drive, or when the
    VFD has no supply because its line contactor has dropped out).
    """
    rated_freq = settings.FAN_MOTOR_RATED_FREQ_HZ

    if not drive_enabled:
        coast_fan(state, zone_temp_c, dt_s)
        return

    # Drive enabled but its output is off while the wheel still turns (after an
    # e-stop and safety reset, or when the supply comes back after a contactor
    # drop-out): without a run command the wheel keeps coasting.
    # With a run command the VFD catches the turning wheel at its present speed
    # ("flying restart") instead of starting from 0 Hz.
    if state.vfd_freq_hz == 0.0 and state.fan_speed_rpm > 0.0:
        if not commands.fan_run:
            coast_fan(state, zone_temp_c, dt_s)
            return
        state.vfd_freq_hz = (state.fan_speed_rpm * settings.FAN_MOTOR_POLE_PAIRS / 60.0)

    # --- VFD output frequency ramps towards the command ---
    if commands.fan_run:
        target_freq_hz = rated_freq * commands.fan_speed_cmd_pct / 100.0
    else:
        target_freq_hz = 0.0
    max_change_hz = rated_freq / settings.FAN_RAMP_TIME_S * dt_s
    change_hz = max(-max_change_hz, min(max_change_hz, target_freq_hz - state.vfd_freq_hz))
    state.vfd_freq_hz += change_hz
    state.fan_running = state.vfd_freq_hz > 0.5   # VFD "running" relay output

    # --- Torque the motor must give ---
    speed_pct = 100.0 * state.vfd_freq_hz / rated_freq
    density = air_density_ratio(zone_temp_c)
    state.fan_load_torque_pct = fan_load_torque_pct(speed_pct, density)

    if state.fan_running:
        friction_torque_pct = bearing_friction_torque_pct(state.bearing_wear_pct)
    else:
        friction_torque_pct = 0.0

    # Accelerating the wheel: torque = inertia x angular acceleration.
    # The rotor turns at frequency / pole pairs.
    angular_accel_rad_per_s2 = (2.0 * math.pi * (change_hz / dt_s)
                                / settings.FAN_MOTOR_POLE_PAIRS)
    accel_torque_nm = settings.FAN_INERTIA_KG_M2 * angular_accel_rad_per_s2
    accel_torque_pct = 100.0 * accel_torque_nm / settings.FAN_MOTOR_RATED_TORQUE_NM

    total_torque_pct = state.fan_load_torque_pct + friction_torque_pct + accel_torque_pct

    # --- Speed: synchronous speed minus slip, slip grows with torque ---
    sync_speed_rpm = 60.0 * state.vfd_freq_hz / settings.FAN_MOTOR_POLE_PAIRS
    slip_rpm = settings.FAN_MOTOR_RATED_SLIP_RPM * total_torque_pct / 100.0
    state.fan_speed_rpm = max(0.0, sync_speed_rpm - slip_rpm) if state.fan_running else 0.0

    # --- Current ---
    state.fan_current_a = motor_current_a(total_torque_pct) if state.fan_running else 0.0

    # --- Winding temperature: first order lag towards the temperature the losses would give ---
    current_ratio = state.fan_current_a / settings.FAN_MOTOR_RATED_CURRENT_A
    loss_ratio = settings.FAN_MOTOR_COPPER_LOSS_SHARE * current_ratio ** 2
    if state.fan_running:
        loss_ratio += settings.FAN_MOTOR_IRON_LOSS_SHARE * state.vfd_freq_hz / rated_freq

    # Extra heat from a worn bearing (zero for a new bearing) goes into the motor.
    extra_friction_pct = friction_torque_pct - settings.BEARING_FRICTION_NEW_PCT if state.fan_running else 0.0
    shaft_speed_rad_per_s = 2.0 * math.pi * state.fan_speed_rpm / 60.0
    extra_friction_kw = (extra_friction_pct / 100.0 * settings.FAN_MOTOR_RATED_TORQUE_NM
                         * shaft_speed_rad_per_s / 1000.0)
    loss_ratio += extra_friction_kw / settings.FAN_MOTOR_RATED_LOSSES_KW

    steady_winding_temp_c = (settings.MOTOR_AMBIENT_TEMP_C
                             + settings.FAN_MOTOR_RATED_TEMP_RISE_K * loss_ratio)
    state.winding_temp_c += ((steady_winding_temp_c - state.winding_temp_c)
                             * dt_s / settings.FAN_MOTOR_THERMAL_TIME_CONSTANT_S)


def coast_fan(state, zone_temp_c, dt_s):
    """The drive is cut (safe torque off): no current, the fan wheel coasts down.

    Only the air and the bearings brake the wheel, so a heavy fan takes
    minutes to stop. The VFD output is off, so its "running" signal drops at once.
    """
    state.vfd_freq_hz = 0.0
    state.fan_running = False
    state.fan_current_a = 0.0

    speed_pct = 100.0 * state.fan_speed_rpm / settings.FAN_MOTOR_SYNC_SPEED_RPM
    state.fan_load_torque_pct = fan_load_torque_pct(speed_pct, air_density_ratio(zone_temp_c))
    braking_torque_pct = state.fan_load_torque_pct
    if state.fan_speed_rpm > 0.0:
        braking_torque_pct += bearing_friction_torque_pct(state.bearing_wear_pct)

    # Deceleration = braking torque / inertia
    braking_torque_nm = braking_torque_pct / 100.0 * settings.FAN_MOTOR_RATED_TORQUE_NM
    decel_rad_per_s2 = braking_torque_nm / settings.FAN_INERTIA_KG_M2
    decel_rpm_per_s = decel_rad_per_s2 * 60.0 / (2.0 * math.pi)
    state.fan_speed_rpm = max(0.0, state.fan_speed_rpm - decel_rpm_per_s * dt_s)

    # No current: the winding only cools down towards the motor ambient.
    state.winding_temp_c += ((settings.MOTOR_AMBIENT_TEMP_C - state.winding_temp_c)
                             * dt_s / settings.FAN_MOTOR_THERMAL_TIME_CONSTANT_S)


def fan_air_power_kw(state):
    """Shaft power the fan wheel puts into the air, in kW.

    All of it ends up as heat in the zone air (friction of the moving air),
    so the fan helps the burner a little.
    """
    shaft_speed_rad_per_s = 2.0 * math.pi * state.fan_speed_rpm / 60.0
    torque_nm = state.fan_load_torque_pct / 100.0 * settings.FAN_MOTOR_RATED_TORQUE_NM
    return torque_nm * shaft_speed_rad_per_s / 1000.0
