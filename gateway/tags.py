"""The gateway's tag table: which PLC address becomes which OPC UA variable.

Every tag names one PLC address and where it appears in the OPC UA address
space, below Objects / Stenter / Section1. The PLC addresses are read through
OpenPLC's own Modbus TCP server, which shows the PLC memory like this:

  %IX100.n  discrete input 800 + n   (inputs the PLC reads from the field)
  %QX100.n  coil 800 + n             (outputs the PLC writes to the field)
  %IW n     input register n
  %QW n     holding register n
  %MW n     holding register 1024 + n

Analog values travel as scaled integers (value x scale), like on the field
side. The gateway divides by the scale, so OPC UA clients see engineering
units directly.
"""

from dataclasses import dataclass

import settings
from plc.link import (ALARMS, MW_ALARM_BASE, PRIORITY_NAMES, SAFE_ACTION_STATUS_NAMES, STATE_NAMES,
                      TRIP_NAMES)

# Modbus start address of each PLC memory area in OpenPLC's server
BIT_BASE = 800            # %IX100.0 / %QX100.0 (byte 100 x 8 bits)
MW_BASE = 1024            # %MW0


@dataclass(frozen=True)
class Tag:
    path: str                 # below Stenter/Section1, e.g. "Fan/MotorCurrent"
    area: str                 # PLC memory area: "IX", "QX", "IW", "QW" or "MW"
    address: int              # bit number in byte 100 (IX, QX) or word number (IW, QW, MW)
    description: str
    scale: float = 0.0        # analog: PLC integer = value x scale; 0 = not analog
    unit: str = ""            # analog: key into UNITS
    eu_range: tuple = (0.0, 0.0)   # analog: normal measuring range (low, high)

    @property
    def kind(self):
        """'bool', 'analog' or 'code' (a whole number with a meaning, like a state)."""
        if self.area in ("IX", "QX"):
            return "bool"
        if self.scale:
            return "analog"
        return "code"


# Engineering units, with their UNECE codes (the code list OPC UA uses for units)
UNITS = {
    "rpm": ("RPM", "rpm", "revolutions per minute"),
    "A": ("AMP", "A", "ampere"),
    "C": ("CEL", "°C", "degree Celsius"),
    "%": ("P1", "%", "percent"),
    "m/min": ("2X", "m/min", "metre per minute"),
    "kN": ("B47", "kN", "kilonewton"),
}

TAGS = [
    # ----- Circulation fan -----
    Tag("Fan/SpeedFeedback", "IW", 100, "Fan speed from the VFD", 1, "rpm", (0, 1500)),
    Tag("Fan/MotorCurrent", "IW", 101, "Fan motor current", 100, "A", (0, 40)),
    Tag("Fan/WindingTemperature", "IW", 102, "Fan motor winding temperature", 10, "C", (0, 200)),
    Tag("Fan/RunningFeedback", "IX", 0, "VFD running relay"),
    Tag("Fan/RunCommand", "QX", 0, "PLC run command to the VFD"),
    Tag("Fan/SpeedCommand", "QW", 100, "PLC speed command to the VFD", 10, "%", (0, 100)),

    # ----- Heating zone -----
    Tag("HeatingZone/T1", "IW", 103, "Zone thermocouple T1", 10, "C", (0, 400)),
    Tag("HeatingZone/T2", "IW", 104, "Zone thermocouple T2", 10, "C", (0, 400)),
    Tag("HeatingZone/T3", "IW", 105, "Zone thermocouple T3", 10, "C", (0, 400)),
    Tag("HeatingZone/ControlledTemperature", "MW", 13,
        "Average of T1, T2 and T3, the value the PLC controls", 10, "C", (0, 400)),
    Tag("HeatingZone/BurnerOutput", "MW", 14, "Output of the PLC's zone temperature controller", 10, "%", (0, 100)),
    Tag("HeatingZone/BurnerFiringCommand", "QW", 101, "PLC firing command to the burner", 10, "%", (0, 100)),
    Tag("HeatingZone/BurnerFiringFeedback", "IW", 106, "Burner firing rate feedback", 10, "%", (0, 100)),
    Tag("HeatingZone/BurnerEnable", "QX", 1, "PLC permission for the burner (gas valve)"),

    # ----- Exhaust damper -----
    Tag("ExhaustDamper/Position", "IW", 110, "Damper position feedback", 10, "%", (0, 100)),
    Tag("ExhaustDamper/Command", "QW", 103, "PLC position command to the damper", 10, "%", (0, 100)),

    # ----- Chain conveyor -----
    Tag("ChainConveyor/LeftSpeed", "IW", 107, "Left chain speed (master drive)", 100, "m/min", (0, 60)),
    Tag("ChainConveyor/RightSpeed", "IW", 108, "Right chain speed (follower drive)", 100, "m/min", (0, 60)),
    Tag("ChainConveyor/Tension", "IW", 109, "Chain tension", 100, "kN", (0, 20)),
    Tag("ChainConveyor/RunCommand", "QX", 2, "PLC run command to both chain drives"),
    Tag("ChainConveyor/SpeedCommand", "QW", 102, "PLC speed command to the chain drives", 100, "m/min", (0, 60)),

    # ----- Safety circuit (read only; the safety relay is hardwired) -----
    Tag("Safety/DoorClosed", "IX", 1, "Chamber door switch"),
    Tag("Safety/EStopReleased", "IX", 2, "Emergency stop button contact"),
    Tag("Safety/SafetyRelayOk", "IX", 3, "Hardwired safety relay status"),

    # ----- Machine state and interlocks, as decided by the PLC -----
    Tag("Machine/State", "MW", 10, "Machine state (PackML number)"),
    Tag("Machine/TripCode", "MW", 11, "First interlock that tripped, 0 = none"),
    Tag("Machine/WarningBits", "MW", 12, "Active warnings, bit 0 = fan current above 110 %"),
    Tag("Machine/InterlockBits", "MW", 16, "Every interlock condition active now, one bit each"),
    Tag("Machine/FieldIoHeartbeat", "IW", 111, "Counter from the field I/O; the PLC checks that it moves"),

    # ----- Advice from the Fault Detective -----
    Tag("Advice/WarningCode", "MW", 20, "Warning code from the Fault Detective (writable)"),
    Tag("Advice/SuspectedComponent", "MW", 21, "Most likely component (writable)"),
    Tag("Advice/SafeAction", "MW", 22, "Suggested safe action (writable)"),
    Tag("Advice/WarningCodeSeenByPlc", "MW", 24, "Warning code as the PLC read it"),
    Tag("Advice/SuspectedComponentSeenByPlc", "MW", 25, "Component as the PLC read it"),
    Tag("Advice/SafeActionSeenByPlc", "MW", 26, "Safe action as the PLC read it"),
    Tag("Advice/SafeActionInForce", "MW", 23, "Safe action the PLC applies now (accepted by the operator)"),
    Tag("Advice/SafeActionStatus", "MW", 27, "What the PLC made of the suggested safe action"),

    # ----- PLC clock (time since the PLC started), used for the alarm time stamps -----
    Tag("Machine/PlcClockHours", "MW", 28, "PLC clock, whole hours since power-up"),
    Tag("Machine/PlcClockSeconds", "MW", 29, "PLC clock, seconds within the hour"),
]

# ----- Alarms, following the ideas of ISA-18.2: four PLC words each -----
for _number, (_name, _text, _priority) in ALARMS.items():
    _base = MW_ALARM_BASE + 4 * (_number - 1)
    TAGS += [
        Tag(f"Alarms/{_name}/Status", "MW", _base, f"Alarm {_number} ({_text}): bit 0 active, bit 1 unacknowledged"),
        Tag(f"Alarms/{_name}/Priority", "MW", _base + 1, "1 low, 2 medium, 3 high"),
        Tag(f"Alarms/{_name}/SinceHours", "MW", _base + 2, "PLC clock when it last became active, hours"),
        Tag(f"Alarms/{_name}/SinceSeconds", "MW", _base + 3, "... and seconds within that hour"),
    ]

# The only tags an OPC UA client may write, with their allowed codes
ADVICE_TAGS = {
    "Advice/WarningCode": settings.ADVICE_WARNING_CODES,
    "Advice/SuspectedComponent": settings.ADVICE_COMPONENTS,
    "Advice/SafeAction": settings.ADVICE_SAFE_ACTIONS,
}
ADVICE_FIRST_MW = 20      # %MW20..%MW22, in the order of ADVICE_TAGS

# Text versions of some codes, so a client does not need the code tables:
# (new path, path of the code tag, code -> text)
TEXT_TAGS = [
    ("Machine/StateName", "Machine/State", STATE_NAMES),
    ("Machine/TripName", "Machine/TripCode", TRIP_NAMES),
    ("Advice/WarningText", "Advice/WarningCode", settings.ADVICE_WARNING_CODES),
    ("Advice/SuspectedComponentText", "Advice/SuspectedComponent", settings.ADVICE_COMPONENTS),
    ("Advice/SafeActionText", "Advice/SafeAction", settings.ADVICE_SAFE_ACTIONS),
    ("Advice/SafeActionInForceText", "Advice/SafeActionInForce", settings.ADVICE_SAFE_ACTIONS),
    ("Advice/SafeActionStatusText", "Advice/SafeActionStatus", SAFE_ACTION_STATUS_NAMES),
] + [(f"Alarms/{name}/PriorityText", f"Alarms/{name}/Priority", PRIORITY_NAMES) for name, _, _ in ALARMS.values()]

# Values worked out from other tags, so a client does not need to unpack bits
# or add up clock words: (path, kind, description, function of the decoded values)
DERIVED_TAGS = [("Machine/PlcClock", "number", "PLC clock in seconds since power-up",
                 lambda v: v["Machine/PlcClockHours"] * 3600.0 + v["Machine/PlcClockSeconds"])]
for _name, _text, _ in ALARMS.values():
    DERIVED_TAGS += [
        (f"Alarms/{_name}/Active", "bool", f"{_text}: the condition is present",
         lambda v, n=_name: bool(v[f"Alarms/{n}/Status"] & 1)),
        (f"Alarms/{_name}/Unacknowledged", "bool", f"{_text}: not yet acknowledged by the operator",
         lambda v, n=_name: bool(v[f"Alarms/{n}/Status"] & 2)),
        (f"Alarms/{_name}/ActiveSince", "number", "PLC clock (s) when it last became active",
         lambda v, n=_name: v[f"Alarms/{n}/SinceHours"] * 3600.0 + v[f"Alarms/{n}/SinceSeconds"]),
    ]


def signed(raw):
    """16-bit register (0..65535) -> signed whole number, like the PLC's INT."""
    return raw - 0x10000 if raw >= 0x8000 else raw


def read_ranges():
    """For each PLC area: (first address, count) that covers all tags in that area."""
    ranges = {}
    for area in ("IX", "QX", "IW", "QW", "MW"):
        addresses = [tag.address for tag in TAGS if tag.area == area]
        ranges[area] = (min(addresses), max(addresses) - min(addresses) + 1)
    return ranges


def decode(tag, raw_value):
    """Raw PLC value -> engineering value: bool, float in the tag's unit, or int code."""
    if tag.kind == "bool":
        return bool(raw_value)
    if tag.kind == "analog":
        return signed(raw_value) / tag.scale
    return signed(raw_value)


def decode_all(raw):
    """raw: dict area -> dict address -> raw value. Output: dict path -> value (tags and texts)."""
    values = {tag.path: decode(tag, raw[tag.area][tag.address]) for tag in TAGS}
    for path, code_path, names in TEXT_TAGS:
        values[path] = names.get(values[code_path], f"unknown code {values[code_path]}")
    for path, _, _, work_out in DERIVED_TAGS:
        values[path] = work_out(values)
    return values
