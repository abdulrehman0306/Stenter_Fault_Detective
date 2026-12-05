"""Interlock and state tests against the real PLC (OpenPLC in Docker) and the twin.

These tests start the Docker stack themselves (twin at 10x speed) and stop it
at the end. They are skipped when Docker is not available. They take a few
minutes, because the PLC's timers run in real time (the damper timer alone is 90 s).

Each test brings the machine into STARTING or RUNNING, forces one twin input
(like forcing an input during commissioning) or acts on the shop floor
(e-stop, door), and checks how the PLC reacts.
"""

import threading
import time

import pytest

import settings
from plc import stack as docker_stack
from plc.link import MW_ADVICE, PlantLink

pytestmark = pytest.mark.plc

# The interlock tests check limits and timers, not control quality: the twin
# runs 10 times faster than real time to keep them short.
TEST_SPEED_FACTOR = 10

STOPPED, STARTING, IDLE, RUNNING, STOPPING, FAULT, HELD = 2, 3, 4, 6, 7, 9, 11

# Allowed state changes (following the ideas of PackML). Any active state may also go to FAULT.
ALLOWED_TRANSITIONS = {
    (STOPPED, IDLE), (IDLE, STARTING), (IDLE, STOPPED), (STARTING, RUNNING), (STARTING, STOPPING),
    (RUNNING, STOPPING), (RUNNING, HELD), (HELD, RUNNING), (HELD, STOPPING), (STOPPING, STOPPED),
    (FAULT, STOPPED),
} | {(state, FAULT) for state in (IDLE, STARTING, RUNNING, HELD, STOPPING)}

RATED_A = settings.FAN_MOTOR_RATED_CURRENT_A
WARNING_A = RATED_A * settings.FAN_CURRENT_WARNING_PCT / 100      # 31.35 A
TRIP_A = RATED_A * settings.FAN_CURRENT_TRIP_PCT / 100            # 35.63 A


def compose(*args):
    return docker_stack.compose(*args, speed_factor=TEST_SPEED_FACTOR)


class StateLog:
    """Collects every state change the PLC makes, from the PLC's own transition log.

    Sampling the state is not enough: STOPPING can end in the very next 50 ms
    scan, and IDLE lasts only from "reset" to "start", so a poll every 50 ms
    can miss them and then report a jump that never happened. The PLC logs its
    last 8 changes (%MW30 count, %MW31..38 entries = old x 100 + new); reading
    that every 50 ms sees every change. If more than 8 came between two reads,
    some are lost, and that is counted so the test cannot pass on them.
    """

    LOG_SIZE = 8
    COUNT_WRAP = 32000

    def __init__(self):
        self.link = PlantLink()
        self.link.connect()
        self.changes = []
        self.lost = 0
        self.running = True
        self.thread = threading.Thread(target=self.watch, daemon=True)
        self.thread.start()

    def watch(self):
        seen = None
        while self.running:
            try:
                words = self.link.read_mw(30, 1 + self.LOG_SIZE)
            except Exception:
                time.sleep(0.05)
                continue
            count, entries = words[0], words[1:]
            if seen is None:
                seen = count
            new = (count - seen) % self.COUNT_WRAP
            if new > self.LOG_SIZE:
                self.lost += new - self.LOG_SIZE
                seen = (count - self.LOG_SIZE) % self.COUNT_WRAP
                new = self.LOG_SIZE
            for i in range(new):
                entry = entries[(seen + i) % self.LOG_SIZE]
                self.changes.append((entry // 100, entry % 100))
            seen = count
            time.sleep(0.05)

    def stop(self):
        self.running = False
        self.thread.join()
        self.link.close()


@pytest.fixture(scope="module")
def stack():
    if docker_stack.docker_command() is None or compose("version").returncode != 0:
        pytest.skip("Docker is not available")
    # Twin and PLC only. The OPC UA gateway owns the advice words: it writes its
    # own advice again whenever the PLC's echo differs, so with it running a test
    # could not write advice straight into the PLC (tests/test_gateway_live.py
    # tests the advice path through the gateway).
    result = compose("up", "-d", "--build", "--force-recreate", "twin", "plc")
    assert result.returncode == 0, result.stderr
    compose("stop", "gateway")

    link = docker_stack.wait_until_ready(60)
    if link is None:
        pytest.fail("PLC did not come up with a healthy link to the twin")

    log = StateLog()
    yield link, log
    log.stop()
    link.close()
    compose("down")


def clean_shop_floor(link):
    link.release_all_forces()
    link.press_estop(False)
    link.open_door(False)
    link.press_safety_reset()
    link.write_advice(0, 0, 0)
    link.end_advice_action()
    link.acknowledge_alarm()


def bring_to(link, target_state):
    """Bring the machine from wherever it is into STARTING or RUNNING, warm."""
    clean_shop_floor(link)
    status = link.plc_status()
    if status["state"] in (STARTING, RUNNING, HELD):
        link.command("stop")
        status = link.wait_for(lambda s: s["state"] == STOPPING, 5)
    if status["state"] == STOPPING:
        # Cool the zone, so the fan run-on ends and the machine stops.
        link.set_zone_temp(60.0)
        assert link.wait_for(lambda s: s["state"] == STOPPED, 30) is not None
    elif status["state"] == FAULT:
        # Cool the zone so the fan may stop, wait until the wheel stands still, then reset.
        link.set_zone_temp(60.0)
        assert link.wait_for(lambda s: not s["fan_run_cmd"], 10) is not None
        assert wait_for_fan_standstill(link, 60)
        # The PLC sees the twin through a 100 ms poll, so give it time to see the
        # stopped fan and the cleared interlocks before pressing the one-shot reset.
        assert link.wait_for(lambda s: s["interlock_bits"] == 0, 30) is not None
        time.sleep(1.0)
        link.command("reset")
        status = link.wait_for(lambda s: s["state"] == STOPPED, 10)
        assert status is not None, f"reset refused: {link.plc_status()}"
    link.set_zone_temp(176.0)
    assert link.wait_for(lambda s: s["interlock_bits"] == 0, 30) is not None
    time.sleep(0.5)
    link.command("reset")
    assert link.wait_for(lambda s: s["state"] == IDLE, 5) is not None
    link.command("start")
    assert link.wait_for(lambda s: s["state"] == STARTING, 5) is not None
    # Fan at speed: the burner is enabled
    assert link.wait_for(lambda s: s["burner_enable"], 20) is not None
    if target_state == RUNNING:
        # At 10x the PLC's PI integral is too slow for the plant, so in STARTING the
        # zone settles on the lower edge of the 5 C "at temperature" band and sensor
        # noise keeps restarting the 60 s timer. These tests check interlocks, not
        # control quality, so hold the simulated zone at the set point until RUNNING.
        deadline = time.monotonic() + settings.RUN_AT_TEMP_HOLD_S + 30
        while link.plc_status()["state"] != RUNNING:
            assert time.monotonic() < deadline, f"not RUNNING: {link.plc_status()}"
            link.set_zone_temp(settings.ZONE_SETPOINT_C)
            time.sleep(1.0)
        time.sleep(2)                              # chain up to speed


def wait_for_fan_standstill(link, timeout_s):
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if link.twin_readings()["fan_speed_fb_rpm"] < 20:
            return True
        time.sleep(0.2)
    return False


def assert_trip(link, trip_code, within_s):
    status = link.wait_for(lambda s: s["state"] == FAULT, within_s)
    assert status is not None, f"no trip within {within_s} s"
    assert status["trip_code"] == trip_code, status["trip_name"]
    assert not status["burner_enable"] and not status["chain_run_cmd"]
    return status


def no_trip_for(link, seconds):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if link.plc_status()["state"] == FAULT:
            return False
        time.sleep(0.1)
    return True


def stays_in(link, state, seconds):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if link.plc_status()["state"] != state:
            return False
        time.sleep(0.1)
    return True


# --------------------------------------------------------------------------
# Normal operation
# --------------------------------------------------------------------------

def test_reset_start_hold_and_stop(stack):
    link, _ = stack
    bring_to(link, RUNNING)
    status = link.plc_status()
    assert status["fan_run_cmd"] and status["burner_enable"] and status["chain_run_cmd"]

    link.command("hold")
    status = link.wait_for(lambda s: s["state"] == HELD, 3)
    assert status is not None and not status["chain_run_cmd"] and status["burner_enable"]

    link.command("start")
    assert link.wait_for(lambda s: s["state"] == RUNNING, 3) is not None

    link.command("stop")
    status = link.wait_for(lambda s: s["state"] == STOPPING, 3)
    assert status is not None
    assert not status["burner_enable"] and not status["chain_run_cmd"] and status["fan_run_cmd"]

    # The fan runs on until the zone is below 80 C
    link.set_zone_temp(70.0)
    status = link.wait_for(lambda s: s["state"] == STOPPED, 10)
    assert status is not None and not status["fan_run_cmd"]


def test_start_is_refused_without_reset(stack):
    link, _ = stack
    bring_to(link, STARTING)
    link.command("stop")
    link.set_zone_temp(60.0)
    assert link.wait_for(lambda s: s["state"] == STOPPED, 15) is not None
    link.command("start")
    assert stays_in(link, STOPPED, 2)


# --------------------------------------------------------------------------
# Interlocks
# --------------------------------------------------------------------------

def test_fan_current_110_percent_gives_a_warning_only(stack):
    link, _ = stack
    bring_to(link, STARTING)
    link.force_input("fan_current_a", WARNING_A - 0.5)
    time.sleep(3)
    assert link.plc_status()["warning_bits"] == 0

    link.force_input("fan_current_a", WARNING_A + 0.5)
    status = link.wait_for(lambda s: s["warning_bits"] & 1, 5)
    assert status is not None
    assert stays_in(link, STARTING, 2)          # a warning, not a trip

    link.release_force("fan_current_a")
    assert link.wait_for(lambda s: s["warning_bits"] == 0, 3) is not None


def test_fan_current_125_percent_trips_and_stops_the_fan(stack):
    link, _ = stack
    bring_to(link, STARTING)
    link.force_input("fan_current_a", TRIP_A - 0.5)     # above 110 %, below 125 %
    assert stays_in(link, STARTING, 3)

    link.force_input("fan_current_a", TRIP_A + 0.5)
    status = assert_trip(link, trip_code=3, within_s=3)
    assert not status["fan_run_cmd"]


def test_over_temperature_on_one_thermocouple_trips(stack):
    link, _ = stack
    bring_to(link, STARTING)
    link.force_input("zone_t3_c", settings.ZONE_OVERTEMP_TRIP_C - 0.5)
    assert stays_in(link, STARTING, 2)

    link.force_input("zone_t3_c", settings.ZONE_OVERTEMP_TRIP_C + 0.5)
    status = assert_trip(link, trip_code=4, within_s=2)
    assert status["fan_run_cmd"]                  # fan keeps running to cool the chamber


def test_door_open_trips_and_stops_the_fan(stack):
    link, _ = stack
    bring_to(link, STARTING)
    link.open_door(True)
    status = assert_trip(link, trip_code=2, within_s=2)
    assert not status["fan_run_cmd"]


def test_estop_trips_the_plc_and_the_safety_relay_cuts_the_drive(stack):
    link, _ = stack
    bring_to(link, STARTING)
    link.press_estop(True)
    status = assert_trip(link, trip_code=1, within_s=2)
    assert not status["fan_run_cmd"]
    twin = link.twin_readings()
    assert not twin["safety_relay_ok"] and twin["fan_current_a"] == 0.0

    # Pulling the e-stop out is not enough: the PLC refuses the reset until
    # the safety relay has been reset by hand.
    link.press_estop(False)
    time.sleep(0.5)
    link.command("reset")
    assert stays_in(link, FAULT, 2)


def test_chain_speed_mismatch_trips(stack):
    link, _ = stack
    bring_to(link, RUNNING)
    left = link.twin_readings()["chain_left_m_per_min"]
    link.force_input("chain_right_m_per_min", left + settings.CHAIN_MISMATCH_TRIP_M_PER_MIN - 0.3)
    assert stays_in(link, RUNNING, settings.CHAIN_MISMATCH_TRIP_DELAY_S + 2)

    link.force_input("chain_right_m_per_min", left + settings.CHAIN_MISMATCH_TRIP_M_PER_MIN + 0.3)
    started = time.monotonic()
    assert_trip(link, trip_code=5, within_s=settings.CHAIN_MISMATCH_TRIP_DELAY_S + 2)
    assert time.monotonic() - started >= settings.CHAIN_MISMATCH_TRIP_DELAY_S - 0.5


def test_damper_not_following_trips_after_the_delay(stack):
    link, _ = stack
    bring_to(link, STARTING)
    link.force_input("damper_pos_pct", 0.0)      # stuck closed, command is 25 % (40 % once RUNNING)
    started = time.monotonic()
    # The machine may go on from STARTING to RUNNING meanwhile; it must not trip early.
    assert no_trip_for(link, settings.DAMPER_ERROR_TRIP_DELAY_S - 5)
    assert_trip(link, trip_code=6, within_s=15)
    assert time.monotonic() - started >= settings.DAMPER_ERROR_TRIP_DELAY_S - 5


def test_lost_link_to_the_twin_trips(stack):
    link, _ = stack
    bring_to(link, STARTING)
    compose("pause", "twin")
    try:
        time.sleep(settings.FIELD_COMMS_TIMEOUT_S + 1.5)
        status = link.plc_status()
    finally:
        compose("unpause", "twin")
    assert status["state"] == FAULT and status["trip_code"] == 10


def test_hardwired_estop_works_while_the_plc_program_is_stopped(stack):
    """Freeze the PLC with fan, chain and burner on, then press the e-stop at the machine."""
    link, _ = stack
    bring_to(link, RUNNING)
    # The zone was held at the set point, so the PI starts low; with the fabric load
    # in RUNNING the burner soon fires harder.
    deadline = time.monotonic() + 20
    while link.twin_readings()["burner_firing_fb_pct"] <= 10 and time.monotonic() < deadline:
        time.sleep(0.2)
    twin = link.twin_readings()
    # Fan running, chain moving, burner firing
    assert twin["fan_current_a"] > 5 and twin["burner_firing_fb_pct"] > 10
    assert twin["chain_left_m_per_min"] > 20

    compose("pause", "plc")                       # PLC frozen: its outputs stay on in the twin
    try:
        link.press_estop(True)
        time.sleep(1.0)
        twin = link.twin_readings()
    finally:
        compose("unpause", "plc")
    assert not twin["safety_relay_ok"]
    assert not twin["fan_running_fb"]
    assert twin["fan_current_a"] == 0.0
    assert twin["burner_firing_fb_pct"] == 0.0
    # 1 real second is 10 simulated seconds here: the chains have stopped.
    assert twin["chain_left_m_per_min"] == 0.0 and twin["chain_right_m_per_min"] == 0.0

    # Back from the freeze, the PLC sees the e-stop and trips too.
    assert_trip(link, trip_code=1, within_s=3)


# --------------------------------------------------------------------------
# Stage 6: alarms (following the ideas of ISA-18.2) and advice handling
# --------------------------------------------------------------------------

DOOR_ALARM, ADVICE_ALARM = 2, 11
FAN_REDUCED, CHAIN_REDUCED, CONTROLLED_STOP = 1, 2, 3
WAITING_FOR_OPERATOR, IN_FORCE, NOT_ALLOWED = 1, 2, 3


def test_alarm_has_priority_time_stamp_and_needs_acknowledgement(stack):
    link, _ = stack
    bring_to(link, STARTING)
    clock_before_s = link.plc_clock_s()
    link.open_door(True)
    assert_trip(link, trip_code=2, within_s=2)
    alarm = link.alarms()[DOOR_ALARM]
    assert alarm["active"] and alarm["unacknowledged"] and alarm["priority"] == 3
    assert clock_before_s <= alarm["since_s"] <= link.plc_clock_s()

    # The door is closed again: no longer active, but it stays in the list
    # until the operator has seen it (acknowledged).
    link.open_door(False)
    time.sleep(0.5)
    alarm = link.alarms()[DOOR_ALARM]
    assert not alarm["active"] and alarm["unacknowledged"]
    link.acknowledge_alarm(DOOR_ALARM)
    time.sleep(0.3)
    alarm = link.alarms()[DOOR_ALARM]
    assert not alarm["active"] and not alarm["unacknowledged"]


def test_plc_clock_runs_with_the_machine(stack):
    link, _ = stack
    start_s = link.plc_clock_s()
    time.sleep(2.0)
    # This stack runs the PLC in real time (only the twin is faster), so its
    # clock gains about 2 s in 2 real seconds (whole seconds, so 1 to 3).
    assert 1 <= link.plc_clock_s() - start_s <= 3


def test_advice_is_a_low_priority_alarm_and_waits_for_the_operator(stack):
    link, _ = stack
    bring_to(link, RUNNING)
    fan_before_pct, _ = link.speed_commands()
    link.write_advice(2, 4, FAN_REDUCED)            # warning, fan motor bearing, reduce fan speed
    time.sleep(0.5)
    alarm = link.alarms()[ADVICE_ALARM]
    assert alarm["active"] and alarm["priority"] == 1
    assert link.safe_action() == (0, WAITING_FOR_OPERATOR)
    assert link.speed_commands()[0] == fan_before_pct      # nothing changes by itself

    link.accept_advice()
    time.sleep(0.5)
    assert link.safe_action() == (FAN_REDUCED, IN_FORCE)
    assert link.speed_commands()[0] == settings.ADVICE_FAN_MIN_SPEED_PCT
    assert link.plc_status()["state"] == RUNNING

    link.end_advice_action()
    time.sleep(0.5)
    assert link.safe_action()[0] == 0
    assert link.speed_commands()[0] == fan_before_pct


def test_chain_speed_is_lowered_only_to_the_plc_limit(stack):
    link, _ = stack
    bring_to(link, RUNNING)
    link.write_advice(2, 7, CHAIN_REDUCED)
    link.accept_advice()
    time.sleep(0.5)
    assert link.safe_action() == (CHAIN_REDUCED, IN_FORCE)
    assert link.speed_commands()[1] == settings.ADVICE_CHAIN_MIN_SPEED_M_PER_MIN


def test_a_safe_action_that_does_not_fit_the_state_is_refused(stack):
    link, _ = stack
    bring_to(link, STARTING)
    link.write_advice(2, 7, CHAIN_REDUCED)          # the chain does not run while heating up
    time.sleep(0.5)
    assert link.safe_action() == (0, NOT_ALLOWED)
    link.accept_advice()
    time.sleep(0.5)
    assert link.safe_action() == (0, NOT_ALLOWED)
    assert stays_in(link, STARTING, 1)


def test_unknown_advice_codes_are_ignored(stack):
    link, _ = stack
    bring_to(link, RUNNING)
    link.write_advice(7, 99, 5)                     # nonsense, as a broken client might write
    link.accept_advice()
    time.sleep(0.5)
    assert not link.alarms()[ADVICE_ALARM]["active"]
    assert link.safe_action() == (0, 0)
    assert link.plc_status()["state"] == RUNNING


def test_accepted_controlled_stop_is_a_normal_stop(stack):
    link, _ = stack
    bring_to(link, RUNNING)
    link.write_advice(3, 8, CONTROLLED_STOP)        # trip expected soon, burner gas valve
    link.accept_advice()
    status = link.wait_for(lambda s: s["state"] == STOPPING, 3)
    assert status is not None and not status["burner_enable"] and status["fan_run_cmd"]


# The advice that could do the most harm, accepted by the operator, and
# nonsense values that skip the gateway's checks.
ADVICE_CASES = [
    ("fan reduced", (3, 4, FAN_REDUCED)),
    ("chain reduced", (3, 7, CHAIN_REDUCED)),
    ("controlled stop given", (3, 8, CONTROLLED_STOP)),
    ("nonsense values", (32767, -1, 32767)),
]
# Interlocks provoked by forcing an input: (name, input, value, trip code)
FORCED_TRIPS = [
    ("over-temperature", "zone_t3_c", settings.ZONE_OVERTEMP_TRIP_C + 0.5, 4),
    ("fan overcurrent", "fan_current_a", TRIP_A + 0.5, 3),
    ("chain mismatch", "chain_right_m_per_min", 0.0, 5),
]


@pytest.mark.parametrize("case_name, advice", ADVICE_CASES, ids=[case[0] for case in ADVICE_CASES])
@pytest.mark.parametrize("trip_name, name, value, trip_code", FORCED_TRIPS, ids=[trip[0] for trip in FORCED_TRIPS])
def test_no_advice_can_block_an_interlock(stack, case_name, advice, trip_name, name, value, trip_code):
    link, _ = stack
    if trip_name == "chain mismatch" and case_name == "controlled stop given":
        pytest.skip("after a stop the chain is off, so there is no chain mismatch to provoke")
    bring_to(link, RUNNING)
    link.write_advice(*advice)
    link.accept_advice()
    time.sleep(0.5)
    # The advice really is in the PLC, and an allowed action really is in force
    assert link.read_mw(MW_ADVICE, 3) == list(advice)
    if case_name != "nonsense values":
        assert link.safe_action()[0] == advice[2]
    link.force_input(name, value)
    assert_trip(link, trip_code=trip_code, within_s=5)


def test_states_only_changed_along_allowed_transitions(stack):
    """Runs last: checks every state change the PLC made during all the tests above."""
    _, log = stack
    assert log.lost == 0
    assert len(log.changes) > 20
    not_allowed = [change for change in log.changes if change not in ALLOWED_TRANSITIONS]
    assert not_allowed == []
