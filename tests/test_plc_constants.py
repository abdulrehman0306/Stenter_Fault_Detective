"""The PLC program keeps its own copy of the limits (a PLC cannot read
settings.py). This test reads the constants from the real program file and
checks that they match settings.py, so the two can never drift apart."""

import re
from pathlib import Path

import pytest

import settings

PLC_PROGRAM = Path(__file__).resolve().parent.parent / "plc" / "program" / "stenter.st"


def plc_constants():
    """Read `NAME : TYPE := value;` lines. TIME values like T#90s become seconds."""
    constants = {}
    pattern = re.compile(r"^\s*([A-Z0-9_]+)\s*:\s*(REAL|INT|TIME)\s*:=\s*([^;]+);")
    for line in PLC_PROGRAM.read_text().splitlines():
        match = pattern.match(line)
        if not match:
            continue
        name, plc_type, value = match.groups()
        if plc_type == "TIME":
            time_match = re.fullmatch(r"T#(\d+)(ms|s)", value.strip())
            number = float(time_match.group(1))
            constants[name] = number / 1000.0 if time_match.group(2) == "ms" else number
        else:
            constants[name] = float(value)
    return constants


PAIRS = [
    ("FAN_RATED_CURRENT_A", settings.FAN_MOTOR_RATED_CURRENT_A),
    ("FAN_CURRENT_WARNING_PCT", settings.FAN_CURRENT_WARNING_PCT),
    ("FAN_CURRENT_TRIP_PCT", settings.FAN_CURRENT_TRIP_PCT),
    ("FAN_CURRENT_WARNING_DELAY", settings.FAN_CURRENT_WARNING_DELAY_S),
    ("FAN_CURRENT_TRIP_DELAY", settings.FAN_CURRENT_TRIP_DELAY_S),
    ("FAN_OPERATING_SPEED_PCT", settings.FAN_OPERATING_SPEED_PCT),
    ("FAN_SYNC_SPEED_RPM", settings.FAN_MOTOR_SYNC_SPEED_RPM),
    ("FAN_AT_SPEED_PCT_OF_CMD", settings.FAN_AT_SPEED_PCT_OF_CMD),
    ("FAN_SPEED_TIMEOUT", settings.FAN_SPEED_TIMEOUT_S),
    ("FAN_FEEDBACK_LOST_DELAY", settings.FAN_FEEDBACK_LOST_DELAY_S),
    ("ZONE_SETPOINT_DEFAULT_C", settings.ZONE_SETPOINT_C),
    ("ZONE_OVERTEMP_TRIP_C", settings.ZONE_OVERTEMP_TRIP_C),
    ("ZONE_AT_TEMP_BAND_C", settings.RUN_AT_TEMP_BAND_C),
    ("ZONE_AT_TEMP_HOLD", settings.RUN_AT_TEMP_HOLD_S),
    ("FAN_STOP_BELOW_C", settings.RUN_FAN_STOP_BELOW_C),
    ("CHAIN_SPEED_DEFAULT_M_PER_MIN", settings.CHAIN_NOMINAL_SPEED_M_PER_MIN),
    ("CHAIN_MISMATCH_TRIP_M_PER_MIN", settings.CHAIN_MISMATCH_TRIP_M_PER_MIN),
    ("CHAIN_MISMATCH_TRIP_DELAY", settings.CHAIN_MISMATCH_TRIP_DELAY_S),
    ("DAMPER_HEATUP_PCT", settings.RUN_HEATUP_DAMPER_PCT),
    ("DAMPER_PRODUCTION_PCT", settings.RUN_PRODUCTION_DAMPER_PCT),
    ("DAMPER_COOLDOWN_PCT", settings.RUN_COOLDOWN_DAMPER_PCT),
    ("DAMPER_ERROR_TRIP_PCT", settings.DAMPER_ERROR_TRIP_PCT),
    ("DAMPER_ERROR_TRIP_DELAY", settings.DAMPER_ERROR_TRIP_DELAY_S),
    ("FIELD_COMMS_TIMEOUT", settings.FIELD_COMMS_TIMEOUT_S),
    ("ZONE_PI_GAIN_PCT_PER_K", settings.ZONE_PI_GAIN_PCT_PER_K),
    ("ZONE_PI_INTEGRAL_TIME_S", settings.ZONE_PI_INTEGRAL_TIME_S),
    ("ADVICE_FAN_MIN_SPEED_PCT", settings.ADVICE_FAN_MIN_SPEED_PCT),
    ("ADVICE_CHAIN_MIN_SPEED_M_PER_MIN", settings.ADVICE_CHAIN_MIN_SPEED_M_PER_MIN),
    ("ADVICE_MAX_WARNING_CODE", max(settings.ADVICE_WARNING_CODES)),
    ("ADVICE_MAX_COMPONENT", max(settings.ADVICE_COMPONENTS)),
    ("ADVICE_MAX_SAFE_ACTION", max(settings.ADVICE_SAFE_ACTIONS)),
]


@pytest.mark.parametrize("plc_name, python_value", PAIRS)
def test_plc_constant_matches_settings(plc_name, python_value):
    assert plc_constants()[plc_name] == pytest.approx(python_value)


def test_pi_cycle_time_matches_the_task_interval():
    program = PLC_PROGRAM.read_text()
    interval_ms = int(re.search(r"INTERVAL\s*:=\s*T#(\d+)ms", program).group(1))
    assert plc_constants()["CYCLE_TIME_S"] == pytest.approx(interval_ms / 1000.0)
    assert plc_constants()["CYCLE_TIME_MS"] == interval_ms        # the PLC clock counts the same scans


def test_alarm_priorities_in_the_plc_match_the_alarm_list():
    """Each alarm call in section 7 sets the priority that plc/link.py (and so OPC UA) names."""
    from plc.link import ALARMS
    program = PLC_PROGRAM.read_text()
    levels = {"PRIORITY_LOW": 1, "PRIORITY_MEDIUM": 2, "PRIORITY_HIGH": 3}
    found = re.findall(r"alarm_(\w+)_priority := (PRIORITY_\w+);", program)
    assert [levels[level] for _, level in found] == [priority for _, _, priority in ALARMS.values()]
