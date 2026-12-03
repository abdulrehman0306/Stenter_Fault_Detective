"""The twin's Modbus registers carry the same values as the twin, within scaling.

These tests run the field server in-process and talk to it like the PLC would.
"""

import asyncio

import pytest
from pymodbus.client import AsyncModbusTcpClient

import settings
from twin import field_io
from twin.faults import FAULT_NAMES
from twin.field_server import publish_measurements, read_plc_commands, read_sim_controls, start_field_server
from twin.machine import new_machine, step_machine

DEVICE = settings.TWIN_MODBUS_DEVICE_ID


def test_scaling_round_trip_including_negative_values():
    for value, scale in [(181.37, 10), (-0.2, 10), (28.43, 100), (0.0, 1), (-3.21, 100)]:
        raw = field_io.to_register(value, scale)
        assert 0 <= raw <= 0xFFFF
        assert field_io.from_register(raw, scale) == pytest.approx(value, abs=0.5 / scale)


async def connected_pair():
    server, port = await start_field_server("127.0.0.1", 0)
    client = AsyncModbusTcpClient("127.0.0.1", port=port)
    await client.connect()
    return server, client


def test_registers_match_the_twin_within_scaling():
    async def check():
        server, client = await connected_pair()
        state, commands, rng = new_machine()
        state.zone_temp_c = 150.0
        commands.fan_run = True
        commands.fan_speed_cmd_pct = 90.0
        for _ in range(400):
            step_machine(state, commands, rng)
        forced = [None] * len(field_io.INPUT_REGISTERS)
        await publish_measurements(server, state, heartbeat=7, forced=forced)

        reply = await client.read_input_registers(0, count=len(field_io.INPUT_REGISTERS), device_id=DEVICE)
        for i, (name, scale) in enumerate(field_io.INPUT_REGISTERS):
            expected = 7 if name == "heartbeat" else state.measured[name]
            assert field_io.from_register(reply.registers[i], scale) == pytest.approx(expected, abs=0.5 / scale), name

        reply = await client.read_discrete_inputs(0, count=len(field_io.DISCRETE_INPUTS), device_id=DEVICE)
        for i, name in enumerate(field_io.DISCRETE_INPUTS):
            assert reply.bits[i] == bool(state.measured[name]), name
        client.close()
        await server.shutdown()

    asyncio.run(check())


def test_plc_writes_become_twin_commands():
    async def check():
        server, client = await connected_pair()
        _, commands, _ = new_machine()
        await client.write_coils(0, [True, True, False], device_id=DEVICE)
        await client.write_registers(0, [900, field_io.to_register(55.5, 10), 3000, 400], device_id=DEVICE)
        await read_plc_commands(server, commands)
        assert commands.fan_run and commands.burner_enable and not commands.chain_run
        assert commands.fan_speed_cmd_pct == pytest.approx(90.0)
        assert commands.burner_firing_cmd_pct == pytest.approx(55.5)
        assert commands.chain_speed_cmd_m_per_min == pytest.approx(30.0)
        assert commands.damper_cmd_pct == pytest.approx(40.0)
        client.close()
        await server.shutdown()

    asyncio.run(check())


def test_shop_floor_actions_and_forces():
    async def check():
        server, client = await connected_pair()
        state, _, _ = new_machine()
        await client.write_register(field_io.SIM_ESTOP_PRESSED, 1, device_id=DEVICE)
        await client.write_register(field_io.SIM_DOOR_OPEN, 1, device_id=DEVICE)
        await client.write_register(field_io.SIM_SET_ZONE_TEMP, 1800, device_id=DEVICE)
        await client.write_register(field_io.SIM_FORCE_VALUE_BASE + 3, 2150, device_id=DEVICE)
        await client.write_register(field_io.SIM_FORCE_ON_BASE + 3, 1, device_id=DEVICE)
        forced = await read_sim_controls(server, state)

        assert not state.estop_released
        assert not state.door_closed
        assert state.zone_temp_c == pytest.approx(180.0)
        assert forced[3] == 2150 and forced[4] is None
        # The warm-start helper acts once and clears itself
        reply = await client.read_holding_registers(field_io.SIM_SET_ZONE_TEMP, count=1, device_id=DEVICE)
        assert reply.registers == [0]
        client.close()
        await server.shutdown()

    asyncio.run(check())


def test_faults_can_be_injected_and_removed_through_the_registers():
    async def check():
        server, client = await connected_pair()
        state, _, _ = new_machine()
        drift = FAULT_NAMES.index("thermocouple_drift")
        base = field_io.SIM_FAULT_BASE + drift * field_io.SIM_FAULT_REGISTERS_PER_FAULT
        start_s = 70_000                                  # needs both 16-bit words
        await client.write_registers(base, [field_io.SIM_FAULT_INJECT, start_s >> 16, start_s & 0xFFFF, 500],
                                     device_id=DEVICE)
        await read_sim_controls(server, state)
        assert state.faults.injected == {"thermocouple_drift": (70_000.0, 0.5)}
        # The command acts once and clears itself
        reply = await client.read_holding_registers(base, count=1, device_id=DEVICE)
        assert reply.registers == [0]

        # The active-fault register shows it only once it has started (answer key, not for the PLC)
        forced = [None] * len(field_io.INPUT_REGISTERS)
        for time_s, expected_bits in [(69_999.0, 0), (70_000.0, 1 << drift)]:
            state.time_s = time_s
            await publish_measurements(server, state, heartbeat=1, forced=forced)
            reply = await client.read_input_registers(field_io.SIM_ACTIVE_FAULTS_REGISTER, count=1, device_id=DEVICE)
            assert reply.registers == [expected_bits]

        await client.write_register(base, field_io.SIM_FAULT_REMOVE, device_id=DEVICE)
        await read_sim_controls(server, state)
        assert state.faults.injected == {}
        client.close()
        await server.shutdown()

    asyncio.run(check())
