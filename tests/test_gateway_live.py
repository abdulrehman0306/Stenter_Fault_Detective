"""The OPC UA gateway against the real PLC (OpenPLC in Docker) and the twin.

Forced twin inputs (like forcing an input during commissioning) give exact,
known values. They must arrive in OPC UA unchanged, within the scaling of the
Modbus registers. Advice written in OPC UA must reach the PLC, and the PLC's
echo must come back.
"""

import asyncio
import time

import pytest
from asyncua import Client, ua

import settings
from plc import stack as docker_stack

pytestmark = pytest.mark.plc

TEST_SPEED_FACTOR = 10
URL = f"opc.tcp://127.0.0.1:{settings.OPCUA_PORT}/stenter/"
USER, PASSWORD = "fault_detective", "live-test-password"


def compose(*args):
    # The test sets its own advice password, so it does not depend on anyone's .env.
    return docker_stack.compose(*args, speed_factor=TEST_SPEED_FACTOR,
                                extra_env={"OPCUA_ADVICE_USER": USER, "OPCUA_ADVICE_PASSWORD": PASSWORD})


@pytest.fixture(scope="module")
def link():
    if docker_stack.docker_command() is None or compose("version").returncode != 0:
        pytest.skip("Docker is not available")
    result = compose("up", "-d", "--build", "--force-recreate")
    assert result.returncode == 0, result.stderr
    link = docker_stack.wait_until_ready(90)
    if link is None:
        pytest.fail("PLC did not come up with a healthy link to the twin")
    yield link
    link.release_all_forces()
    link.close()
    compose("down")


async def read_values(paths, user=None):
    """Read OPC UA variables by path below Stenter/Section1. Output: dict path -> value."""
    client = Client(URL)
    if user:
        client.set_user(user)
        client.set_password(PASSWORD)
    # The gateway container may still be starting: retry the connection for a while.
    deadline = time.monotonic() + 30
    while True:
        try:
            await client.connect()
            break
        except Exception:
            if time.monotonic() > deadline:
                raise
            await asyncio.sleep(1)
    try:
        ns = await client.get_namespace_index(settings.OPCUA_NAMESPACE_URI)
        values = {}
        for path in paths:
            node = client.get_node(ua.NodeId("Stenter.Section1." + path.replace("/", "."), ns))
            values[path] = await node.read_value()
        return values
    finally:
        await client.disconnect()


async def write_advice(codes):
    client = Client(URL)
    client.set_user(USER)
    client.set_password(PASSWORD)
    async with client:
        ns = await client.get_namespace_index(settings.OPCUA_NAMESPACE_URI)
        for path, code in codes.items():
            node = client.get_node(ua.NodeId("Stenter.Section1." + path.replace("/", "."), ns))
            await node.write_value(ua.DataValue(ua.Variant(code, ua.VariantType.Int16)))


def test_forced_twin_inputs_arrive_in_opc_ua_within_scaling(link):
    forced = {"fan_current_a": 23.45, "zone_t3_c": 187.3, "chain_right_m_per_min": 29.87,
              "damper_pos_pct": 41.2, "fan_speed_fb_rpm": 1234}
    paths = {"fan_current_a": "Fan/MotorCurrent", "zone_t3_c": "HeatingZone/T3",
             "chain_right_m_per_min": "ChainConveyor/RightSpeed", "damper_pos_pct": "ExhaustDamper/Position",
             "fan_speed_fb_rpm": "Fan/SpeedFeedback"}
    for name, value in forced.items():
        link.force_input(name, value)
    link.open_door(True)
    time.sleep(1.5)        # twin update, PLC poll (100 ms) and gateway poll (200 ms)

    values = asyncio.run(read_values(list(paths.values()) + ["Safety/DoorClosed", "Machine/StateName"]))
    for name, value in forced.items():
        assert values[paths[name]] == pytest.approx(value, abs=0.01), name
    assert values["Safety/DoorClosed"] is False
    assert values["Machine/StateName"] == "STOPPED"

    link.release_all_forces()
    link.open_door(False)


def test_advice_reaches_the_plc_and_comes_back(link):
    asyncio.run(write_advice({"Advice/WarningCode": 2, "Advice/SuspectedComponent": 3, "Advice/SafeAction": 1}))
    time.sleep(1.5)
    # In the PLC (read directly over Modbus): the advice words and the PLC's own echo
    assert link.read_mw(20, 3) == [2, 3, 1]
    assert link.read_mw(24, 3) == [2, 3, 1]
    # And back in OPC UA
    values = asyncio.run(read_values(["Advice/WarningCodeSeenByPlc", "Advice/SuspectedComponentSeenByPlc",
                                      "Advice/SafeActionSeenByPlc", "Advice/SuspectedComponentText"]))
    assert values == {"Advice/WarningCodeSeenByPlc": 2, "Advice/SuspectedComponentSeenByPlc": 3,
                      "Advice/SafeActionSeenByPlc": 1, "Advice/SuspectedComponentText": "thermocouple T3"}
    # Advice alone changes nothing in the machine
    status = link.plc_status()
    assert status["state_name"] == "STOPPED" and not status["fan_run_cmd"] and not status["burner_enable"]
    asyncio.run(write_advice({"Advice/WarningCode": 0, "Advice/SuspectedComponent": 0, "Advice/SafeAction": 0}))
