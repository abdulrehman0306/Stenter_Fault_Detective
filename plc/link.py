"""Talk to the running PLC and twin from outside (tests, demo, later the gateway).

PLC side (OpenPLC's own Modbus TCP server):
  %MW n  = holding register 1024 + n   (commands and status)
  %IW n  = input register n            (what the PLC reads from the twin)
  %QW n  = holding register n          (what the PLC writes to the twin)
  %QX n.m = coil 8*n + m

Twin side (the field device): shop-floor actions and test forces, see twin/field_io.py.
"""

import time

from pymodbus.client import ModbusTcpClient

import settings
from twin import field_io
from twin.faults import FAULT_NAMES

MW_BASE = 1024

# PLC memory words (see the VAR block of plc/program/stenter.st)
MW_CMD_START = 0
MW_CMD_STOP = 1
MW_CMD_RESET = 2
MW_CMD_HOLD = 3
MW_ZONE_SETPOINT = 5
MW_CHAIN_SPEED_SP = 6
MW_MACHINE_STATE = 10
MW_TRIP_CODE = 11
MW_WARNING_BITS = 12
MW_ZONE_TEMP_X10 = 13
MW_BURNER_OUTPUT_X10 = 14
MW_INTERLOCK_BITS = 16
# Stage 6: advice handling, PLC clock and alarms
MW_CMD_ACCEPT_ADVICE = 4       # operator accepts the suggested safe action
MW_CMD_END_ADVICE_ACTION = 7   # operator ends it
MW_CMD_ACK_ALARM = 8           # alarm number to acknowledge, ACK_ALL = all
ACK_ALL = 99
MW_ADVICE = 20                 # %MW20..22 warning code, component, safe action
MW_SAFE_ACTION_IN_FORCE = 23
MW_SAFE_ACTION_STATUS = 27
MW_CLOCK_HOURS = 28            # %MW28 hours, %MW29 seconds within the hour
MW_ALARM_BASE = 40             # alarm n at %MW40 + 4 (n - 1): status, priority, since hours, since seconds

STATE_NAMES = {2: "STOPPED", 3: "STARTING", 4: "IDLE", 6: "RUNNING", 7: "STOPPING", 9: "FAULT", 11: "HELD"}
TRIP_NAMES = {0: "none", 1: "emergency stop", 2: "door open", 3: "fan overcurrent", 4: "over-temperature",
              5: "chain speed mismatch", 6: "damper not following", 7: "fan not at speed",
              8: "fan run feedback lost", 10: "field I/O comms lost"}

# The PLC's alarms (section 7 of the program): number -> (OPC UA name, text, priority)
ALARMS = {
    1: ("EmergencyStop", "emergency stop", 3),
    2: ("DoorOpen", "chamber door open", 3),
    3: ("FanOvercurrent", "fan motor current above 125 %", 3),
    4: ("OverTemperature", "zone over-temperature", 3),
    5: ("ChainSpeedMismatch", "chain speed mismatch", 3),
    6: ("DamperNotFollowing", "exhaust damper not following its command", 3),
    7: ("FanNotAtSpeed", "fan not at speed", 3),
    8: ("FanFeedbackLost", "fan run feedback lost", 3),
    9: ("FieldIoCommsLost", "field I/O communication lost", 3),
    10: ("FanCurrentWarning", "fan motor current above 110 %", 2),
    11: ("FaultDetectiveAdvice", "Fault Detective advisory alarm", 1),
}
PRIORITY_NAMES = {1: "low", 2: "medium", 3: "high"}
SAFE_ACTION_STATUS_NAMES = {0: "no action suggested", 1: "waiting for the operator",
                            2: "accepted and in force", 3: "not allowed in this state"}

# Bits of interlock_bits (%MW16)
INTERLOCK_BITS = {"estop": 1, "door": 2, "fan_overcurrent": 4, "overtemp": 8, "chain_mismatch": 16,
                  "damper": 32, "fan_not_at_speed": 64, "fan_feedback_lost": 128, "comms_lost": 512}


def signed(raw):
    return raw - 0x10000 if raw >= 0x8000 else raw


class PlantLink:
    """Two Modbus TCP connections: one to the PLC, one to the twin."""

    def __init__(self, plc_host="127.0.0.1", plc_port=5502, twin_host="127.0.0.1",
                 twin_port=settings.TWIN_MODBUS_PORT):
        self.plc = ModbusTcpClient(plc_host, port=plc_port, timeout=2)
        self.twin = ModbusTcpClient(twin_host, port=twin_port, timeout=2)

    def connect(self):
        return self.plc.connect() and self.twin.connect()

    def close(self):
        self.plc.close()
        self.twin.close()

    # ----- PLC -----
    def write_mw(self, index, value):
        self.plc.write_register(MW_BASE + index, value & 0xFFFF)

    def read_mw(self, index, count=1):
        reply = self.plc.read_holding_registers(MW_BASE + index, count=count)
        if reply.isError():
            raise ConnectionError(f"PLC read failed: {reply}")
        return [signed(r) for r in reply.registers]

    def command(self, name):
        """Press an operator button: start, stop, reset or hold."""
        index = {"start": MW_CMD_START, "stop": MW_CMD_STOP, "reset": MW_CMD_RESET, "hold": MW_CMD_HOLD}[name]
        self.write_mw(index, 1)

    def plc_status(self):
        words = self.read_mw(MW_MACHINE_STATE, 7)
        outputs = self.plc.read_coils(800, count=3).bits     # %QX100.0 = coil 800
        return {
            "state": words[0],
            "state_name": STATE_NAMES.get(words[0], str(words[0])),
            "trip_code": words[1],
            "trip_name": TRIP_NAMES.get(words[1], str(words[1])),
            "warning_bits": words[2],
            "zone_temp_c": words[3] / 10.0,
            "burner_output_pct": words[4] / 10.0,
            "interlock_bits": words[6],
            "fan_run_cmd": outputs[0],
            "burner_enable": outputs[1],
            "chain_run_cmd": outputs[2],
        }

    # ----- Stage 6: advice, safe actions and alarms -----

    def write_advice(self, warning_code, component, safe_action):
        """Write the three advice words straight into the PLC (as the gateway does,
        but without its checks: tests use this to try any value, even nonsense)."""
        for offset, value in enumerate((warning_code, component, safe_action)):
            self.write_mw(MW_ADVICE + offset, value)

    def accept_advice(self):
        self.write_mw(MW_CMD_ACCEPT_ADVICE, 1)

    def end_advice_action(self):
        self.write_mw(MW_CMD_END_ADVICE_ACTION, 1)

    def acknowledge_alarm(self, number=ACK_ALL):
        self.write_mw(MW_CMD_ACK_ALARM, number)

    def safe_action(self):
        """Output: (action in force, status) as the PLC decided them."""
        in_force = self.read_mw(MW_SAFE_ACTION_IN_FORCE)[0]
        status = self.read_mw(MW_SAFE_ACTION_STATUS)[0]
        return in_force, status

    def plc_clock_s(self):
        hours, seconds = self.read_mw(MW_CLOCK_HOURS, 2)
        return hours * 3600 + seconds

    def alarms(self):
        """Every alarm: dict number -> {active, unacknowledged, priority, since_s}."""
        words = self.read_mw(MW_ALARM_BASE, 4 * len(ALARMS))
        result = {}
        for number in ALARMS:
            status, priority, hours, seconds = words[4 * (number - 1): 4 * number]
            result[number] = {"active": bool(status & 1), "unacknowledged": bool(status & 2),
                              "priority": priority, "since_s": hours * 3600 + seconds}
        return result

    def speed_commands(self):
        """What the PLC sends to the drives now: (fan speed command %, chain speed command m/min)."""
        reply = self.plc.read_holding_registers(100, count=3)       # %QW100..%QW102
        fan_raw, _, chain_raw = reply.registers
        return signed(fan_raw) / 10.0, signed(chain_raw) / 100.0

    # ----- Twin -----

    def twin_write(self, address, value):
        self.twin.write_register(address, value & 0xFFFF, device_id=settings.TWIN_MODBUS_DEVICE_ID)

    def twin_readings(self):
        """Twin sensor values in engineering units, its simulated time and the active simulated faults."""
        count = field_io.INPUT_REGISTER_COUNT
        reply = self.twin.read_input_registers(0, count=count, device_id=settings.TWIN_MODBUS_DEVICE_ID)
        if reply.isError():
            raise ConnectionError(f"twin read failed: {reply}")
        regs = reply.registers
        values = {name: field_io.from_register(regs[i], scale)
                  for i, (name, scale) in enumerate(field_io.INPUT_REGISTERS)}
        values["sim_time_s"] = ((regs[field_io.SIM_TIME_REGISTER] << 16)
                                | regs[field_io.SIM_TIME_REGISTER + 1]) / 10.0
        fault_bits = regs[field_io.SIM_ACTIVE_FAULTS_REGISTER]
        values["active_faults"] = [name for i, name in enumerate(FAULT_NAMES) if fault_bits & (1 << i)]
        bits = self.twin.read_discrete_inputs(0, count=len(field_io.DISCRETE_INPUTS),
                                              device_id=settings.TWIN_MODBUS_DEVICE_ID).bits
        for i, name in enumerate(field_io.DISCRETE_INPUTS):
            values[name] = bits[i]
        return values

    def press_estop(self, pressed=True):
        self.twin_write(field_io.SIM_ESTOP_PRESSED, 1 if pressed else 0)

    def open_door(self, opened=True):
        self.twin_write(field_io.SIM_DOOR_OPEN, 1 if opened else 0)

    def press_safety_reset(self):
        self.twin_write(field_io.SIM_SAFETY_RESET, 1)

    def set_zone_temp(self, temp_c):
        self.twin_write(field_io.SIM_SET_ZONE_TEMP, int(round(temp_c * 10)))

    def force_input(self, name, value):
        """Force one twin input register to a value in engineering units."""
        names = [n for n, _ in field_io.INPUT_REGISTERS]
        i = names.index(name)
        scale = field_io.INPUT_REGISTERS[i][1]
        self.twin_write(field_io.SIM_FORCE_VALUE_BASE + i, field_io.to_register(value, scale))
        self.twin_write(field_io.SIM_FORCE_ON_BASE + i, 1)

    def release_force(self, name):
        names = [n for n, _ in field_io.INPUT_REGISTERS]
        self.twin_write(field_io.SIM_FORCE_ON_BASE + names.index(name), 0)

    def release_all_forces(self):
        for i in range(len(field_io.INPUT_REGISTERS)):
            self.twin_write(field_io.SIM_FORCE_ON_BASE + i, 0)

    def inject_fault(self, name, start_s, severity):
        """Inject a simulated fault into the twin, starting at start_s (twin simulated time)."""
        base = field_io.SIM_FAULT_BASE + FAULT_NAMES.index(name) * field_io.SIM_FAULT_REGISTERS_PER_FAULT
        start = int(round(start_s))
        self.twin_write(base + 1, start >> 16)
        self.twin_write(base + 2, start & 0xFFFF)
        self.twin_write(base + 3, int(round(severity * 1000)))
        self.twin_write(base, field_io.SIM_FAULT_INJECT)    # last: the twin acts on this one

    def remove_fault(self, name):
        base = field_io.SIM_FAULT_BASE + FAULT_NAMES.index(name) * field_io.SIM_FAULT_REGISTERS_PER_FAULT
        self.twin_write(base, field_io.SIM_FAULT_REMOVE)

    # ----- Waiting -----
    def wait_for(self, condition, timeout_s, poll_s=0.1):
        """Wait until condition(plc_status) is true. Output: the status, or None on timeout."""
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            status = self.plc_status()
            if condition(status):
                return status
            time.sleep(poll_s)
        return None
