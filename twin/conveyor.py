"""Chain conveyor: left and right chain, each on its own drive.

The left drive is the master. The right drive follows it, never perfectly,
so there is always a tiny speed difference. Chain tension comes from the
pretension (set by the fabric width) plus drag in the chain rails, which
grows with speed.
"""

import settings


def step_conveyor(state, commands, dt_s, drives_enabled=True, follower_slip_pct=0.0):
    """Advance both chain drives by one time step (ramp towards the command).

    drives_enabled is False when the safety relay has cut the chain drives.
    Then the chains are not driven any more: friction in the rails and the
    fabric tension stop them within about two seconds, much faster than the
    normal VFD ramp.
    follower_slip_pct is how far the follower chain falls behind the master
    (0 when healthy; grows with the chain desynchronisation fault).
    """
    if commands.chain_run and drives_enabled:
        target_m_per_min = max(0.0, min(settings.CHAIN_MAX_SPEED_M_PER_MIN,
                                        commands.chain_speed_cmd_m_per_min))
    else:
        target_m_per_min = 0.0

    if drives_enabled:
        max_change = settings.CHAIN_RAMP_M_PER_MIN_PER_S * dt_s
    else:
        max_change = settings.CHAIN_COAST_STOP_M_PER_MIN_PER_S * dt_s
    change = max(-max_change, min(max_change, target_m_per_min - state.chain_left_m_per_min))
    state.chain_left_m_per_min += change

    follower_factor = 1.0 + (settings.CHAIN_RIGHT_FOLLOWER_ERROR_PCT - follower_slip_pct) / 100.0
    state.chain_right_m_per_min = state.chain_left_m_per_min * follower_factor

    mean_speed = (state.chain_left_m_per_min + state.chain_right_m_per_min) / 2.0
    state.chain_tension_kn = (settings.CHAIN_PRETENSION_KN
                              + settings.CHAIN_DRAG_KN_PER_M_PER_MIN * mean_speed)
