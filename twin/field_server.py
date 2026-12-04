"""The twin as a Modbus TCP field device for the PLC.

It works like a remote I/O station: it keeps its register table up to date
with the sensor values, takes the actuator commands the PLC writes into it,
and does not make any decisions of its own.

The physics runs on a simulated clock. TWIN_SPEED_FACTOR = 10 means 10
simulated seconds pass per real second (useful for tests and demos); 1 is
real time.

Run it:
    python -m twin.field_server
"""

import asyncio
import os
import time

from pymodbus.server import ModbusTcpServer
from pymodbus.simulator import DataType, SimData, SimDevice

import settings
from twin import field_io
from twin.faults import FAULT_NAMES, active_fault_names, inject_fault, remove_fault
from twin.machine import new_machine, step_machine

# Modbus function codes, used to pick the register table in the pymodbus datastore
COILS_FC = 1
DISCRETE_INPUTS_FC = 2
HOLDING_REGISTERS_FC = 3
INPUT_REGISTERS_FC = 4

DEVICE = settings.TWIN_MODBUS_DEVICE_ID


async def start_field_server(host, port):
    """Start the Modbus TCP server with four separate register tables, all zero.

    Output: (server, port it listens on). Port 0 picks a free port (tests).
    """
    input_register_count = field_io.INPUT_REGISTER_COUNT   # + simulated time and active faults
    device = SimDevice(DEVICE, simdata=(
        [SimData(0, count=len(field_io.COILS), values=0, datatype=DataType.BITS)],
        [SimData(0, count=len(field_io.DISCRETE_INPUTS), values=0, datatype=DataType.BITS)],
        [SimData(0, count=field_io.HOLDING_REGISTER_COUNT, values=0, datatype=DataType.REGISTERS)],
        [SimData(0, count=input_register_count, values=0, datatype=DataType.REGISTERS)],
    ))
    server = ModbusTcpServer(device, address=(host, port))
    await server.serve_forever(background=True)
    listening_port = server.transport.sockets[0].getsockname()[1]
    return server, listening_port


async def read_plc_commands(server, commands):
    """Copy the coils and command registers the PLC has written into the twin's commands."""
    coils = await server.async_getValues(DEVICE, COILS_FC, 0, len(field_io.COILS))
    commands.fan_run = bool(coils[0])
    commands.burner_enable = bool(coils[1])
    commands.chain_run = bool(coils[2])

    raw = await server.async_getValues(DEVICE, HOLDING_REGISTERS_FC, 0, len(field_io.COMMAND_REGISTERS))
    values = [field_io.from_register(raw[i], scale)
              for i, (_, scale) in enumerate(field_io.COMMAND_REGISTERS)]
    commands.fan_speed_cmd_pct = values[0]
    commands.burner_firing_cmd_pct = values[1]
    commands.chain_speed_cmd_m_per_min = values[2]
    commands.damper_cmd_pct = values[3]


async def read_sim_controls(server, state):
    """Apply shop-floor actions (e-stop, door, reset), the warm-start helper and fault injection.

    Output: list of forced raw values (None where an input is not forced).
    """
    sim = await server.async_getValues(DEVICE, HOLDING_REGISTERS_FC, field_io.SIM_ESTOP_PRESSED,
                                       field_io.HOLDING_REGISTER_COUNT - field_io.SIM_ESTOP_PRESSED)

    def sim_register(address):
        return sim[address - field_io.SIM_ESTOP_PRESSED]

    state.estop_released = sim_register(field_io.SIM_ESTOP_PRESSED) == 0
    state.door_closed = sim_register(field_io.SIM_DOOR_OPEN) == 0

    # One-shot actions: act once, then clear the register again.
    if sim_register(field_io.SIM_SAFETY_RESET) != 0:
        state.safety_reset_pressed = True
        await server.async_setValues(DEVICE, HOLDING_REGISTERS_FC, field_io.SIM_SAFETY_RESET, [0])
    zone_raw = sim_register(field_io.SIM_SET_ZONE_TEMP)
    if zone_raw != 0:
        zone_temp_c = field_io.from_register(zone_raw, 10)
        state.zone_temp_c = zone_temp_c
        for i, offset in enumerate(settings.THERMOCOUPLE_POSITION_OFFSETS_C):
            state.thermocouple_tip_temps_c[i] = zone_temp_c + offset
        await server.async_setValues(DEVICE, HOLDING_REGISTERS_FC, field_io.SIM_SET_ZONE_TEMP, [0])

    # Fault injection: one-shot commands, like the reset button.
    for i, name in enumerate(FAULT_NAMES):
        base = field_io.SIM_FAULT_BASE + i * field_io.SIM_FAULT_REGISTERS_PER_FAULT
        command = sim_register(base)
        if command == field_io.SIM_FAULT_INJECT:
            start_s = (sim_register(base + 1) << 16) + sim_register(base + 2)
            severity = sim_register(base + 3) / 1000.0
            inject_fault(state.faults, name, start_s, severity)
            print(f"SIMULATED FAULT injected: {name}, starts at {start_s} s, severity {severity:g}", flush=True)
        elif command == field_io.SIM_FAULT_REMOVE:
            remove_fault(state.faults, name)
            print(f"SIMULATED FAULT removed: {name}", flush=True)
        if command != 0:
            await server.async_setValues(DEVICE, HOLDING_REGISTERS_FC, base, [0])

    forced = []
    for i in range(len(field_io.INPUT_REGISTERS)):
        if sim_register(field_io.SIM_FORCE_ON_BASE + i) != 0:
            forced.append(sim_register(field_io.SIM_FORCE_VALUE_BASE + i))
        else:
            forced.append(None)
    return forced


async def publish_measurements(server, state, heartbeat, forced):
    """Write the sensor values (and any test forces) into the register tables."""
    measured = state.measured
    bits = [bool(measured[name]) for name in field_io.DISCRETE_INPUTS]
    await server.async_setValues(DEVICE, DISCRETE_INPUTS_FC, 0, bits)

    registers = []
    for i, (name, scale) in enumerate(field_io.INPUT_REGISTERS):
        value = heartbeat if name == "heartbeat" else measured[name]
        raw = field_io.to_register(value, scale)
        if forced[i] is not None:
            raw = forced[i]
        registers.append(raw)

    # Simulated time in tenths of a second, 32 bit, high word first
    sim_time_tenths = int(round(state.time_s * 10)) & 0xFFFFFFFF
    registers += [sim_time_tenths >> 16, sim_time_tenths & 0xFFFF]

    # Active simulated faults as bits (answer key for logging, never for the PLC)
    active = active_fault_names(state.faults, state.time_s)
    registers.append(sum(1 << i for i, name in enumerate(FAULT_NAMES) if name in active))
    await server.async_setValues(DEVICE, INPUT_REGISTERS_FC, 0, registers)


async def run_twin(server, speed_factor, seed=settings.RANDOM_SEED):
    """Run the physics on the simulated clock and keep the registers up to date, forever."""
    state, commands, rng = new_machine(seed)
    dt_s = settings.TIME_STEP_S
    heartbeat = 0
    sim_time_owed_s = 0.0
    last_real_s = time.monotonic()

    while True:
        await read_plc_commands(server, commands)
        forced = await read_sim_controls(server, state)

        # Step the physics for the simulated time that belongs to the real time
        # that has passed. If the computer was busy, catch up, but at most half a
        # real second's worth, so a long pause does not make the machine jump.
        now_real_s = time.monotonic()
        # A late pass means the computer (or the Docker VM) paused the twin, and the
        # PLC may then see a frozen heartbeat. Log it, so a "comms lost" trip can be traced.
        late_s = now_real_s - last_real_s - max(settings.TWIN_UPDATE_INTERVAL_S / speed_factor, 0.005)
        if late_s > 0.5:
            print(f"twin loop {late_s:.1f} s late (real time)", flush=True)
        sim_time_owed_s += (now_real_s - last_real_s) * speed_factor
        sim_time_owed_s = min(sim_time_owed_s, 0.5 * speed_factor)
        last_real_s = now_real_s
        while sim_time_owed_s >= dt_s:
            step_machine(state, commands, rng, dt_s)
            sim_time_owed_s -= dt_s

        heartbeat = (heartbeat + 1) % 30000
        await publish_measurements(server, state, heartbeat, forced)
        # Faster clock, more frequent updates: the registers stay as fresh in
        # simulated time as in real time (but not more often than every 5 ms).
        await asyncio.sleep(max(settings.TWIN_UPDATE_INTERVAL_S / speed_factor, 0.005))


async def main():
    host = os.environ.get("TWIN_HOST", "0.0.0.0")
    port = int(os.environ.get("TWIN_PORT", settings.TWIN_MODBUS_PORT))
    speed_factor = float(os.environ.get("TWIN_SPEED_FACTOR", settings.TWIN_DEFAULT_SPEED_FACTOR))
    seed = int(os.environ.get("TWIN_SEED") or settings.RANDOM_SEED)     # empty = default seed
    server, port = await start_field_server(host, port)
    print(f"Twin field device on {host}:{port}, speed factor {speed_factor:g}, seed {seed} "
          f"(simulated machine)", flush=True)
    for name, (start_s, severity) in settings.INJECTED_FAULTS.items():
        print(f"SIMULATED FAULT from settings: {name}, starts at {start_s:g} s, severity {severity:g}", flush=True)
    await run_twin(server, speed_factor, seed)


if __name__ == "__main__":
    asyncio.run(main())
