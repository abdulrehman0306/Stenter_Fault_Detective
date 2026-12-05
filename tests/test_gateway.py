"""The OPC UA gateway, against a stand-in PLC (no Docker needed).

The stand-in is a Modbus TCP server with the same memory layout as OpenPLC's
(%IX100 at discrete input 800, %IW at input registers, %MW at holding
register 1024 and up). Each test sets raw PLC values, runs the gateway and
reads or writes it as an OPC UA client would.
"""

import asyncio
import socket

import pytest
from asyncua import Client, ua
from asyncua.crypto.cert_gen import setup_self_signed_certificate
from cryptography.x509.oid import ExtendedKeyUsageOID
from pymodbus.server import ModbusTcpServer
from pymodbus.simulator import DataType, SimData, SimDevice

import settings
from gateway.server import build_server, plc_client, run_gateway
from gateway.tags import TAGS

USER, PASSWORD = "fault_detective", "test-only-password"
DEVICE = 1
COILS_FC, DISCRETE_INPUTS_FC, HOLDING_REGISTERS_FC, INPUT_REGISTERS_FC = 1, 2, 3, 4


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


async def start_fake_plc():
    """A Modbus server shaped like OpenPLC's memory, all zero. Output: (server, port)."""
    device = SimDevice(DEVICE, simdata=(
        [SimData(0, count=1000, values=0, datatype=DataType.BITS)],         # coils (%QX at 800+)
        [SimData(0, count=1000, values=0, datatype=DataType.BITS)],         # discrete inputs (%IX at 800+)
        [SimData(0, count=1200, values=0, datatype=DataType.REGISTERS)],    # holding (%QW, %MW at 1024+)
        [SimData(0, count=200, values=0, datatype=DataType.REGISTERS)],     # input registers (%IW)
    ))
    port = free_port()
    server = ModbusTcpServer(device, address=("127.0.0.1", port))
    await server.serve_forever(background=True)
    return server, port


class Rig:
    """Fake PLC + running gateway, for one test."""

    async def start(self, cert_dir):
        self.plc, plc_port = await start_fake_plc()
        self.opcua_port = free_port()
        self.url = f"opc.tcp://127.0.0.1:{self.opcua_port}/stenter/"
        self.server, nodes = await build_server(self.opcua_port, "127.0.0.1", USER, PASSWORD, cert_dir)
        await self.server.start()
        self.plc_client = plc_client("127.0.0.1", plc_port)
        self.task = asyncio.create_task(run_gateway(self.server, nodes, self.plc_client, poll_interval_s=0.05))
        return self

    async def set_plc(self, fc, address, values):
        await self.plc.async_setValues(DEVICE, fc, address, values)

    async def get_plc(self, fc, address, count):
        return list(await self.plc.async_getValues(DEVICE, fc, address, count))

    async def stop(self):
        self.task.cancel()
        self.plc_client.close()
        await self.server.stop()
        await self.plc.shutdown()


async def node(client, path):
    ns = await client.get_namespace_index(settings.OPCUA_NAMESPACE_URI)
    return client.get_node(ua.NodeId("Stenter.Section1." + path.replace("/", "."), ns))


def run(test, tmp_path):
    """Run an async test body with a fresh rig."""
    async def body():
        rig = await Rig().start(tmp_path / "certs")
        try:
            await test(rig)
        finally:
            await rig.stop()
    asyncio.run(body())


# --------------------------------------------------------------------------

def test_values_arrive_in_engineering_units(tmp_path):
    async def test(rig):
        await rig.set_plc(INPUT_REGISTERS_FC, 101, [2843])              # %IW101 fan current 28.43 A
        await rig.set_plc(INPUT_REGISTERS_FC, 105, [1813])              # %IW105 T3 181.3 C
        await rig.set_plc(INPUT_REGISTERS_FC, 108, [0x10000 - 5])       # %IW108 right chain -0.05 m/min (noise)
        await rig.set_plc(DISCRETE_INPUTS_FC, 801, [True])              # %IX100.1 door closed
        await rig.set_plc(COILS_FC, 800, [True])                        # %QX100.0 fan run
        await rig.set_plc(HOLDING_REGISTERS_FC, 1024 + 10, [6, 4])      # %MW10 RUNNING, %MW11 trip 4
        await asyncio.sleep(0.5)

        async with Client(rig.url) as client:
            assert await (await node(client, "Fan/MotorCurrent")).read_value() == pytest.approx(28.43)
            assert await (await node(client, "HeatingZone/T3")).read_value() == pytest.approx(181.3)
            assert await (await node(client, "ChainConveyor/RightSpeed")).read_value() == pytest.approx(-0.05)
            assert await (await node(client, "Safety/DoorClosed")).read_value() is True
            assert await (await node(client, "Safety/EStopReleased")).read_value() is False
            assert await (await node(client, "Fan/RunCommand")).read_value() is True
            assert await (await node(client, "Machine/State")).read_value() == 6
            assert await (await node(client, "Machine/StateName")).read_value() == "RUNNING"
            assert await (await node(client, "Machine/TripName")).read_value() == "over-temperature"

            # Quality and time stamp come with every value
            data_value = await (await node(client, "Fan/MotorCurrent")).read_data_value()
            assert data_value.StatusCode.is_good()
            assert data_value.SourceTimestamp is not None

            # Analog values carry their unit and range
            current = await node(client, "Fan/MotorCurrent")
            unit = await (await current.get_child(ua.QualifiedName("EngineeringUnits", 0))).read_value()
            assert unit.DisplayName.Text == "A"
            eu_range = await (await current.get_child(ua.QualifiedName("EURange", 0))).read_value()
            assert (eu_range.Low, eu_range.High) == (0.0, 40.0)
    run(test, tmp_path)


def test_every_tag_is_in_the_address_space(tmp_path):
    async def test(rig):
        async with Client(rig.url) as client:
            for tag in TAGS:
                await (await node(client, tag.path)).read_value()       # raises if the node is missing
    run(test, tmp_path)


def test_anonymous_clients_cannot_write_anything(tmp_path):
    async def test(rig):
        async with Client(rig.url) as client:
            for path in ["Advice/WarningCode", "Fan/MotorCurrent"]:
                variable = await node(client, path)
                with pytest.raises(ua.UaStatusCodeError):
                    await variable.write_value(ua.DataValue(ua.Variant(2, ua.VariantType.Int16)))
        assert await rig.get_plc(HOLDING_REGISTERS_FC, 1024 + 20, 3) == [0, 0, 0]
    run(test, tmp_path)


def test_wrong_password_is_refused(tmp_path):
    async def test(rig):
        client = Client(rig.url)
        client.set_user(USER)
        client.set_password("not-the-password")
        with pytest.raises(Exception):
            await client.connect()
    run(test, tmp_path)


def test_advice_is_forwarded_and_nothing_else_is_written(tmp_path):
    async def test(rig):
        await asyncio.sleep(0.3)
        holding_before = await rig.get_plc(HOLDING_REGISTERS_FC, 0, 1200)
        coils_before = await rig.get_plc(COILS_FC, 0, 1000)

        client = Client(rig.url)
        client.set_user(USER)
        client.set_password(PASSWORD)
        async with client:
            for path, code in [("Advice/WarningCode", 2), ("Advice/SuspectedComponent", 3), ("Advice/SafeAction", 1)]:
                await (await node(client, path)).write_value(ua.DataValue(ua.Variant(code, ua.VariantType.Int16)))
            await asyncio.sleep(0.5)
            assert await (await node(client, "Advice/SuspectedComponentText")).read_value() == "thermocouple T3"

            # Even a logged-in client cannot write a PLC value
            with pytest.raises(ua.UaStatusCodeError):
                await (await node(client, "Fan/SpeedCommand")).write_value(
                    ua.DataValue(ua.Variant(10.0, ua.VariantType.Double)))

            # An unknown code is refused: the last valid advice stays
            await (await node(client, "Advice/SafeAction")).write_value(
                ua.DataValue(ua.Variant(99, ua.VariantType.Int16)))
            await asyncio.sleep(0.5)
            assert await (await node(client, "Advice/SafeAction")).read_value() == 1

        # Only %MW20..%MW22 changed in the PLC
        holding_after = await rig.get_plc(HOLDING_REGISTERS_FC, 0, 1200)
        changed = [address for address in range(1200) if holding_after[address] != holding_before[address]]
        assert changed == [1044, 1045, 1046]
        assert holding_after[1044:1047] == [2, 3, 1]
        assert await rig.get_plc(COILS_FC, 0, 1000) == coils_before
    run(test, tmp_path)


def test_values_are_marked_bad_when_the_plc_is_lost(tmp_path):
    async def test(rig):
        await rig.set_plc(INPUT_REGISTERS_FC, 101, [1600])
        await asyncio.sleep(0.3)
        async with Client(rig.url) as client:
            current = await node(client, "Fan/MotorCurrent")
            assert (await current.read_data_value()).StatusCode.is_good()
            await rig.plc.shutdown()
            await asyncio.sleep(2.5)
            data_value = await current.read_data_value(raise_on_bad_status=False)
            assert data_value.StatusCode.value == ua.StatusCodes.BadCommunicationError
            # OPC UA rule: a Bad value is empty, so nobody can use an old value by mistake
            assert data_value.Value.Value is None
    run(test, tmp_path)


def test_secure_endpoint_signs_and_encrypts(tmp_path):
    async def test(rig):
        key_file, cert_file = tmp_path / "client_key.pem", tmp_path / "client_cert.der"
        await setup_self_signed_certificate(key_file, cert_file, "urn:stenter-test-client", "localhost",
                                            [ExtendedKeyUsageOID.CLIENT_AUTH], {"commonName": "test client"})
        client = Client(rig.url)
        client.application_uri = "urn:stenter-test-client"
        await client.set_security_string(f"Basic256Sha256,SignAndEncrypt,{cert_file},{key_file}")
        client.set_user(USER)
        client.set_password(PASSWORD)
        async with client:
            assert client.security_policy.Mode == ua.MessageSecurityMode.SignAndEncrypt
            await (await node(client, "Advice/WarningCode")).write_value(
                ua.DataValue(ua.Variant(1, ua.VariantType.Int16)))
            await asyncio.sleep(0.3)
        assert await rig.get_plc(HOLDING_REGISTERS_FC, 1044, 1) == [1]
    run(test, tmp_path)
