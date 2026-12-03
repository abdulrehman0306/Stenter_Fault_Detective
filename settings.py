"""All numbers of the simulated stenter dryer section in one place.

The machine, its values and all data in this project are simulated. The values
are chosen to be realistic for one dryer section (one chamber) of a textile
stenter, not copied from any real machine.
"""

import math

# ---------------------------------------------------------------------------
# Simulation
# ---------------------------------------------------------------------------
RANDOM_SEED = 42            # fixed seed: the same run gives the same numbers
TIME_STEP_S = 0.1           # physics step of the twin
RECORD_INTERVAL_S = 1.0     # how often a run is written to the results table

AMBIENT_TEMP_C = 25.0        # mill hall air, also the fresh air drawn into the zone
MOTOR_AMBIENT_TEMP_C = 40.0  # air around the fan motor, which sits on top of the hot chamber

# ---------------------------------------------------------------------------
# Circulation fan: 15 kW, 4-pole induction motor on a VFD
# ---------------------------------------------------------------------------
FAN_MOTOR_RATED_POWER_KW = 15.0
FAN_MOTOR_RATED_CURRENT_A = 28.5      # nameplate at 400 V, 50 Hz
FAN_MOTOR_NO_LOAD_CURRENT_A = 10.0    # magnetising current, flows even with no load
FAN_MOTOR_RATED_FREQ_HZ = 50.0
FAN_MOTOR_POLE_PAIRS = 2              # 4-pole motor: 1500 rpm synchronous at 50 Hz
FAN_MOTOR_RATED_SPEED_RPM = 1465.0    # nameplate speed at rated load (35 rpm slip)

FAN_MOTOR_SYNC_SPEED_RPM = 60.0 * FAN_MOTOR_RATED_FREQ_HZ / FAN_MOTOR_POLE_PAIRS
FAN_MOTOR_RATED_SLIP_RPM = FAN_MOTOR_SYNC_SPEED_RPM - FAN_MOTOR_RATED_SPEED_RPM
FAN_MOTOR_RATED_TORQUE_NM = FAN_MOTOR_RATED_POWER_KW * 1000.0 / (
    2.0 * math.pi * FAN_MOTOR_RATED_SPEED_RPM / 60.0)

# The fan wheel is heavy. Its inertia sets the extra torque needed to speed it up.
FAN_INERTIA_KG_M2 = 5.0
FAN_RAMP_TIME_S = 30.0                # VFD ramp time 0 -> 50 Hz (and 50 -> 0 Hz)
FAN_OPERATING_SPEED_PCT = 90.0        # normal running speed, % of 50 Hz

# Shaft power the fan wheel needs at 50 Hz when the air is at ambient temperature.
# Hot air is thinner, so the same fan needs less power when the zone is hot.
FAN_SHAFT_POWER_FULL_SPEED_COLD_KW = 13.0

# Bearing friction as % of rated motor torque. A new bearing is about 1 %.
BEARING_FRICTION_NEW_PCT = 1.0

# Motor heating: winding temperature rise above ambient at rated losses, and how
# slowly the motor warms up (thermal time constant of a 15 kW TEFC motor).
FAN_MOTOR_RATED_TEMP_RISE_K = 80.0
FAN_MOTOR_THERMAL_TIME_CONSTANT_S = 1800.0
FAN_MOTOR_RATED_LOSSES_KW = 1.5       # about 91 % efficiency at rated load
FAN_MOTOR_COPPER_LOSS_SHARE = 0.7     # part of rated losses that grows with current squared
FAN_MOTOR_IRON_LOSS_SHARE = 0.3       # part that depends on frequency, not on load

# Motor protection limits (the PLC will use these from Stage 2 on)
FAN_CURRENT_WARNING_PCT = 110.0
FAN_CURRENT_TRIP_PCT = 125.0

# ---------------------------------------------------------------------------
# Heating zone: modulating gas burner, one chamber of hot circulating air
# ---------------------------------------------------------------------------
BURNER_MAX_POWER_KW = 250.0
BURNER_TIME_CONSTANT_S = 8.0          # gas valve actuator and flame follow the command this fast

# Everything that has to be heated: chamber steel, insulation, nozzles, air.
ZONE_HEAT_CAPACITY_KJ_PER_K = 1500.0

# Heat losses
AIR_SPECIFIC_HEAT_KJ_PER_KG_K = 1.006
EXHAUST_MAX_FLOW_KG_PER_S = 0.8       # exhaust air with the damper fully open
EXHAUST_LEAK_FLOW_KG_PER_S = 0.03     # air that still escapes with the damper closed
ZONE_WALL_LOSS_KW_PER_K = 0.15        # through insulation and the fabric slots

# Fabric load: this section's share of heating and drying the wet fabric.
# It grows with chain speed (more fabric per minute) and with zone temperature.
FABRIC_LOAD_KW_PER_K_AT_NOMINAL_SPEED = 0.39   # about 60 kW at 180 C and 30 m/min

# Three type K thermocouples in the same zone. Each sits at a slightly different
# spot (small fixed offset) and has its own response time (sheath and mounting).
THERMOCOUPLE_POSITION_OFFSETS_C = (0.8, -0.5, 0.3)
THERMOCOUPLE_TIME_CONSTANTS_S = (12.0, 15.0, 14.0)
# Healthy thermocouples agree within this band, compared over a short average.
# Single raw samples are not compared: noise alone can spread them by about 3 C.
THERMOCOUPLE_HEALTHY_BAND_C = 3.0
THERMOCOUPLE_COMPARE_WINDOW_S = 10.0

# Process values
ZONE_SETPOINT_C = 180.0
ZONE_OVERTEMP_TRIP_C = 210.0

# ---------------------------------------------------------------------------
# Chain conveyor: left and right chain, each on its own drive (master and follower)
# ---------------------------------------------------------------------------
CHAIN_NOMINAL_SPEED_M_PER_MIN = 30.0
CHAIN_MAX_SPEED_M_PER_MIN = 80.0
CHAIN_RAMP_M_PER_MIN_PER_S = 3.0      # 0 -> 30 m/min in 10 s
CHAIN_COAST_STOP_M_PER_MIN_PER_S = 15.0  # drives cut by the safety relay: 30 m/min -> 0 in 2 s
CHAIN_RIGHT_FOLLOWER_ERROR_PCT = 0.1  # the follower drive is never exactly equal
CHAIN_PRETENSION_KN = 6.0             # set by the width setting, present at standstill
CHAIN_DRAG_KN_PER_M_PER_MIN = 0.04    # friction in the chain rails grows with speed

# ---------------------------------------------------------------------------
# Exhaust damper with an electric actuator
# ---------------------------------------------------------------------------
DAMPER_RATE_PCT_PER_S = 1.5           # 0 -> 100 % in about 67 s

# ---------------------------------------------------------------------------
# Measurement noise (standard deviation) on every sensor
# ---------------------------------------------------------------------------
NOISE_FAN_SPEED_RPM = 2.0
NOISE_FAN_CURRENT_A = 0.15
NOISE_WINDING_TEMP_C = 0.3
NOISE_ZONE_TEMP_C = 0.3
NOISE_BURNER_FIRING_PCT = 0.3
NOISE_CHAIN_SPEED_M_PER_MIN = 0.05
NOISE_CHAIN_TENSION_KN = 0.05
NOISE_DAMPER_POS_PCT = 0.2

# ---------------------------------------------------------------------------
# Healthy run used in Stage 1 (stand-in sequence, replaced by the PLC in Stage 2)
# ---------------------------------------------------------------------------
RUN_START_DELAY_S = 10.0                # machine sits idle before the start button
RUN_HEATUP_DAMPER_PCT = 25.0            # keep heat in while heating up
RUN_PRODUCTION_DAMPER_PCT = 40.0        # exhaust the moisture from the fabric
RUN_AT_TEMP_BAND_C = 5.0                # zone counts as "at temperature" within this band
RUN_AT_TEMP_HOLD_S = 60.0               # ... for this long, before fabric starts
RUN_SPEED_CHANGE_AT_S = 45 * 60.0       # operator raises the chain speed once
RUN_SPEED_AFTER_CHANGE_M_PER_MIN = 40.0
RUN_STOP_AT_S = 60 * 60.0               # end of production
RUN_COOLDOWN_DAMPER_PCT = 100.0         # open the damper to cool down faster
RUN_FAN_STOP_BELOW_C = 80.0             # fan runs on until the zone is cool enough
RUN_DURATION_S = 100 * 60.0

# Zone temperature controller (PI). Stage 1 used it in the stand-in sequence;
# from Stage 2 on the same values are in the PLC program (plc/program/stenter.st),
# and a test checks that both agree.
ZONE_PI_GAIN_PCT_PER_K = 4.0
ZONE_PI_INTEGRAL_TIME_S = 300.0

# ---------------------------------------------------------------------------
# Stage 2: PLC limits and timings. The PLC program holds its own copy of each
# value (a PLC does not read Python files); a test checks that they agree.
# ---------------------------------------------------------------------------
FAN_CURRENT_WARNING_DELAY_S = 2.0     # current above 110 % this long -> warning
FAN_CURRENT_TRIP_DELAY_S = 1.0        # current above 125 % this long -> trip
CHAIN_MISMATCH_TRIP_M_PER_MIN = 1.5   # left and right chain differ by more than this ...
CHAIN_MISMATCH_TRIP_DELAY_S = 3.0     # ... for this long -> trip
DAMPER_ERROR_TRIP_PCT = 10.0          # damper further than this from its command ...
DAMPER_ERROR_TRIP_DELAY_S = 90.0      # ... for this long (longer than a full stroke) -> trip
FAN_AT_SPEED_PCT_OF_CMD = 95.0        # fan counts as "at speed" above this
FAN_SPEED_TIMEOUT_S = 60.0            # fan must reach speed within this time
FAN_FEEDBACK_LOST_DELAY_S = 2.0       # run command on but no run feedback this long -> trip
FIELD_COMMS_TIMEOUT_S = 2.0           # twin heartbeat not changing this long -> trip

# ---------------------------------------------------------------------------
# Stage 2: twin as a Modbus TCP field device
# ---------------------------------------------------------------------------
TWIN_MODBUS_PORT = 5020
TWIN_MODBUS_DEVICE_ID = 1
TWIN_UPDATE_INTERVAL_S = 0.05         # real seconds between register updates
# Simulated seconds per real second. 1 = real time. Tests and demos use more,
# so a 19 minute heat-up does not take 19 real minutes. The PLC's own timers
# always run in real time.
TWIN_DEFAULT_SPEED_FACTOR = 1.0

PLC_MODBUS_PORT = 502                 # OpenPLC's own Modbus TCP server inside its container
