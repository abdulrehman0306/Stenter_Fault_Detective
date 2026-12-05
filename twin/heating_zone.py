"""Heating zone: burner, zone temperature, exhaust damper and thermocouples.

The physics in plain words:
- The zone is one big lump of steel, insulation and air with one temperature.
- Heat in: burner power plus the fan power that ends up in the air.
- Heat out: hot exhaust air (more with the damper open), losses through the
  walls, and the wet fabric that is heated and dried.
- Change of temperature = (heat in - heat out) / heat capacity.
- Each thermocouple is a small metal tip that needs some seconds to follow
  the air around it, and sits at a spot that is slightly warmer or cooler.
"""

import settings
from twin.fan import fan_air_power_kw


def step_burner(state, commands, dt_s, gas_valve_powered=True, stuck_min_pct=0.0):
    """Burner firing follows the command with the valve and flame lag.

    When the burner is not enabled, or the safety relay has cut the power to the
    gas safety valve, the valve closes at once and the firing goes straight to zero.
    stuck_min_pct > 0: the modulating valve is stuck open (injected fault) and
    does not close below that firing; the safety valve still shuts it off.
    """
    if commands.burner_enable and gas_valve_powered:
        firing_cmd_pct = max(0.0, min(100.0, commands.burner_firing_cmd_pct))
        firing_cmd_pct = max(firing_cmd_pct, stuck_min_pct)
        state.burner_firing_pct += ((firing_cmd_pct - state.burner_firing_pct)
                                    * dt_s / settings.BURNER_TIME_CONSTANT_S)
    else:
        state.burner_firing_pct = 0.0


def step_damper(state, commands, dt_s, stick_band_pct=0.0, rate_factor=1.0):
    """The damper actuator moves towards the command at a fixed speed.

    A healthy damper has stick_band_pct 0 and rate_factor 1. A sticky damper
    (injected fault) only moves while it is further than stick_band_pct from
    its command, so it stops short, and moves at rate_factor of normal speed.
    """
    target_pct = max(0.0, min(100.0, commands.damper_cmd_pct))
    error_pct = target_pct - state.damper_pos_pct
    if abs(error_pct) <= stick_band_pct:
        return
    max_move_pct = settings.DAMPER_RATE_PCT_PER_S * rate_factor * dt_s
    move_pct = max(-max_move_pct, min(max_move_pct, error_pct))
    state.damper_pos_pct += move_pct


def zone_heat_flows_kw(state):
    """All heat flows into and out of the zone, in kW.

    Input: state (MachineState). Output: dict of heat flows in kW.
    Useful for checking the heat balance and for plots.
    """
    temp_above_ambient_k = state.zone_temp_c - settings.AMBIENT_TEMP_C

    burner_kw = settings.BURNER_MAX_POWER_KW * state.burner_firing_pct / 100.0
    fan_kw = fan_air_power_kw(state)

    # Exhaust: the air that leaves is replaced by cold fresh air, which must be heated.
    exhaust_flow_kg_per_s = max(settings.EXHAUST_LEAK_FLOW_KG_PER_S,
                                settings.EXHAUST_MAX_FLOW_KG_PER_S * state.damper_pos_pct / 100.0)
    exhaust_kw = exhaust_flow_kg_per_s * settings.AIR_SPECIFIC_HEAT_KJ_PER_KG_K * temp_above_ambient_k

    wall_kw = settings.ZONE_WALL_LOSS_KW_PER_K * temp_above_ambient_k

    # More fabric per minute (higher chain speed) takes more heat out of the zone.
    mean_chain_speed = (state.chain_left_m_per_min + state.chain_right_m_per_min) / 2.0
    speed_ratio = mean_chain_speed / settings.CHAIN_NOMINAL_SPEED_M_PER_MIN
    fabric_kw = settings.FABRIC_LOAD_KW_PER_K_AT_NOMINAL_SPEED * speed_ratio * temp_above_ambient_k

    return {
        "burner_kw": burner_kw,
        "fan_kw": fan_kw,
        "exhaust_kw": exhaust_kw,
        "wall_kw": wall_kw,
        "fabric_kw": fabric_kw,
    }


def step_zone_temperature(state, dt_s):
    """Advance the true zone air temperature by one time step."""
    flows = zone_heat_flows_kw(state)
    heat_in_kw = flows["burner_kw"] + flows["fan_kw"]
    heat_out_kw = flows["exhaust_kw"] + flows["wall_kw"] + flows["fabric_kw"]
    # kW = kJ/s, so (kJ/s) * s / (kJ/K) gives K
    state.zone_temp_c += (heat_in_kw - heat_out_kw) * dt_s / settings.ZONE_HEAT_CAPACITY_KJ_PER_K


def step_thermocouples(state, dt_s):
    """Each thermocouple tip follows the air at its spot with its own lag."""
    for i in range(3):
        local_air_temp_c = state.zone_temp_c + settings.THERMOCOUPLE_POSITION_OFFSETS_C[i]
        time_constant_s = settings.THERMOCOUPLE_TIME_CONSTANTS_S[i]
        state.thermocouple_tip_temps_c[i] += ((local_air_temp_c - state.thermocouple_tip_temps_c[i])
                                              * dt_s / time_constant_s)
