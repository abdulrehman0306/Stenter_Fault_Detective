"""Stand-in start-up, run and shut-down sequence for the Stage 1 healthy run.

This is NOT the PLC. It only exists so the twin can run on its own in Stage 1.
From Stage 2 on, the PLC program owns the machine states, interlocks and
alarms, and this file is no longer used for control.

Steps of a normal day:
  idle       machine stopped and cold
  fan_start  circulation fan ramps up, damper to heat-up position
  heat_up    burner on, temperature controller brings the zone to set point
  production zone at temperature: chain runs, damper to production position
  cool_down  burner off, chain stopped, fan runs on with the damper open
  stopped    zone cool enough, fan off
"""

from dataclasses import dataclass

import settings


@dataclass
class SequenceState:
    phase: str = "idle"
    at_temp_since_s: float = -1.0       # when the zone first came into the band, -1 if not
    pi_integral_pct: float = 0.0        # integral part of the temperature controller


def zone_temp_pi(seq, measured_temp_c, dt_s):
    """PI temperature controller for the burner.

    Inputs: seq (SequenceState, holds the integral), measured_temp_c (C), dt_s (s).
    Output: burner firing command in %, limited to 0..100.
    Anti-windup: the integral only grows while the output is not at a limit,
    otherwise it would wind up during the long heat-up at 100 % and the zone
    would overshoot the set point.
    """
    error_k = settings.ZONE_SETPOINT_C - measured_temp_c
    proportional_pct = settings.ZONE_PI_GAIN_PCT_PER_K * error_k
    output_pct = proportional_pct + seq.pi_integral_pct

    output_at_limit = (output_pct >= 100.0 and error_k > 0) or (output_pct <= 0.0 and error_k < 0)
    if not output_at_limit:
        seq.pi_integral_pct += (settings.ZONE_PI_GAIN_PCT_PER_K * error_k * dt_s
                                / settings.ZONE_PI_INTEGRAL_TIME_S)
    return max(0.0, min(100.0, output_pct))


def step_sequence(seq, commands, measured, time_s, dt_s):
    """Decide the commands for this time step from the sensor readings.

    Inputs: seq (SequenceState), commands (Commands, changed in place),
    measured (sensor dict from the twin), time_s and dt_s (s).
    """
    # The controller uses the average of the three thermocouples.
    zone_temp_c = (measured["zone_t1_c"] + measured["zone_t2_c"] + measured["zone_t3_c"]) / 3.0

    if seq.phase == "idle":
        if time_s >= settings.RUN_START_DELAY_S:
            seq.phase = "fan_start"
            commands.fan_run = True
            commands.fan_speed_cmd_pct = settings.FAN_OPERATING_SPEED_PCT
            commands.damper_cmd_pct = settings.RUN_HEATUP_DAMPER_PCT

    elif seq.phase == "fan_start":
        # Only fire the burner when the fan is moving the air at speed,
        # otherwise heat would build up at the burner.
        speed_needed_rpm = 0.95 * settings.FAN_MOTOR_SYNC_SPEED_RPM * commands.fan_speed_cmd_pct / 100.0
        if measured["fan_speed_fb_rpm"] >= speed_needed_rpm:
            seq.phase = "heat_up"
            commands.burner_enable = True

    elif seq.phase == "heat_up":
        if abs(zone_temp_c - settings.ZONE_SETPOINT_C) <= settings.RUN_AT_TEMP_BAND_C:
            if seq.at_temp_since_s < 0:
                seq.at_temp_since_s = time_s
            if time_s - seq.at_temp_since_s >= settings.RUN_AT_TEMP_HOLD_S:
                seq.phase = "production"
                commands.chain_run = True
                commands.chain_speed_cmd_m_per_min = settings.CHAIN_NOMINAL_SPEED_M_PER_MIN
                commands.damper_cmd_pct = settings.RUN_PRODUCTION_DAMPER_PCT
        else:
            seq.at_temp_since_s = -1.0

    elif seq.phase == "production":
        if time_s >= settings.RUN_SPEED_CHANGE_AT_S:
            commands.chain_speed_cmd_m_per_min = settings.RUN_SPEED_AFTER_CHANGE_M_PER_MIN
        if time_s >= settings.RUN_STOP_AT_S:
            seq.phase = "cool_down"
            commands.burner_enable = False
            commands.chain_run = False
            commands.damper_cmd_pct = settings.RUN_COOLDOWN_DAMPER_PCT

    elif seq.phase == "cool_down":
        # The fan keeps running so the hot chamber does not cook the fan
        # bearings and the chain with standing heat.
        if zone_temp_c < settings.RUN_FAN_STOP_BELOW_C:
            seq.phase = "stopped"
            commands.fan_run = False
            commands.damper_cmd_pct = 0.0

    # The temperature controller works whenever the burner is enabled.
    if commands.burner_enable:
        commands.burner_firing_cmd_pct = zone_temp_pi(seq, zone_temp_c, dt_s)
    else:
        commands.burner_firing_cmd_pct = 0.0
        seq.pi_integral_pct = 0.0
