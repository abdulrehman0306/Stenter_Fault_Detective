"""Register map of the twin as a Modbus TCP field device.

The PLC (OpenPLC) polls these registers like it would poll a remote I/O
station. Modbus registers hold 16-bit whole numbers, so every analog value is
sent as value x scale, e.g. 181.3 C x 10 = 1813. The PLC divides by the same
scale. Negative values (noise around zero) use two's complement, which the
PLC reads back correctly because it declares these inputs as INT (signed).

Where each register appears in the PLC (OpenPLC "slave device" mapping):
  discrete inputs 0..n  -> %IX100.0, %IX100.1, ...
  coils 0..n            <- %QX100.0, %QX100.1, ...
  input registers 0..n  -> %IW100, %IW101, ...
  holding registers 0..n<- %QW100, %QW101, ...
"""

# Discrete inputs (function code 2): read by the PLC -> %IX100.x
DISCRETE_INPUTS = [
    "fan_running_fb",      # %IX100.0  VFD "running" relay
    "door_closed",         # %IX100.1  chamber door switch
    "estop_released",      # %IX100.2  e-stop button contact (monitoring only)
    "safety_relay_ok",     # %IX100.3  safety relay status
]

# Coils (function code 15): written by the PLC <- %QX100.x
COILS = [
    "fan_run",             # %QX100.0
    "burner_enable",       # %QX100.1
    "chain_run",           # %QX100.2
]

# Input registers (function code 4): read by the PLC -> %IW100 ...
# (name, scale): register value = round(value x scale)
INPUT_REGISTERS = [
    ("fan_speed_fb_rpm", 1),           # %IW100
    ("fan_current_a", 100),            # %IW101
    ("fan_winding_temp_c", 10),        # %IW102
    ("zone_t1_c", 10),                 # %IW103
    ("zone_t2_c", 10),                 # %IW104
    ("zone_t3_c", 10),                 # %IW105
    ("burner_firing_fb_pct", 10),      # %IW106
    ("chain_left_m_per_min", 100),     # %IW107
    ("chain_right_m_per_min", 100),    # %IW108
    ("chain_tension_kn", 100),         # %IW109
    ("damper_pos_pct", 10),            # %IW110
    ("heartbeat", 1),                  # %IW111  counts up on every update; the PLC checks it moves
]
# More input registers that the PLC does not poll, for logging and tests only:
# the twin's simulated time in tenths of a second (32 bit, high word first),
# and which injected faults are active (bit i = FAULT_NAMES[i] in twin/faults.py).
# The Fault Detective must never read these: they are the answer key.
SIM_TIME_REGISTER = len(INPUT_REGISTERS)
SIM_ACTIVE_FAULTS_REGISTER = SIM_TIME_REGISTER + 2
INPUT_REGISTER_COUNT = SIM_ACTIVE_FAULTS_REGISTER + 1

# Holding registers 0..3 (function code 16): written by the PLC <- %QW100 ...
COMMAND_REGISTERS = [
    ("fan_speed_cmd_pct", 10),         # %QW100
    ("burner_firing_cmd_pct", 10),     # %QW101
    ("chain_speed_cmd_m_per_min", 100),  # %QW102
    ("damper_cmd_pct", 10),            # %QW103
]

# Holding registers from 100 on: simulation control. The PLC never sees these.
# They stand for things a person does on the shop floor (press the e-stop,
# open a door) and for test forces, like forcing an input during commissioning.
SIM_ESTOP_PRESSED = 100        # 1 = e-stop pressed in, 0 = pulled out (released)
SIM_DOOR_OPEN = 101            # 1 = door open
SIM_SAFETY_RESET = 102         # write 1 = press the blue safety reset button once
SIM_SET_ZONE_TEMP = 103        # write C x 10 = set the zone to this temperature once (warm start for tests)
SIM_FORCE_VALUE_BASE = 110     # 110 + i: forced raw value for input register i
SIM_FORCE_ON_BASE = 130        # 130 + i: 1 = force input register i to that value

# Fault injection (simulated faults), 4 registers per fault, fault i at 150 + 4 i
# in the order of FAULT_NAMES in twin/faults.py:
#   +0 command: write 1 = inject with the values below, 2 = remove (the twin
#      clears it back to 0 once done)
#   +1, +2 start time in simulated seconds, 32 bit, high word first
#   +3 severity x 1000 (0..1000)
SIM_FAULT_BASE = 150
SIM_FAULT_REGISTERS_PER_FAULT = 4
SIM_FAULT_INJECT = 1
SIM_FAULT_REMOVE = 2
SIM_FAULT_COUNT = 7            # number of faults in twin/faults.py (a test checks it)
HOLDING_REGISTER_COUNT = SIM_FAULT_BASE + SIM_FAULT_COUNT * SIM_FAULT_REGISTERS_PER_FAULT


def to_register(value, scale):
    """Scale a value into one signed 16-bit register (two's complement)."""
    raw = int(round(value * scale))
    raw = max(-32768, min(32767, raw))
    return raw & 0xFFFF


def from_register(raw, scale):
    """Turn one register back into a value (signed 16-bit)."""
    if raw >= 0x8000:
        raw -= 0x10000
    return raw / scale
