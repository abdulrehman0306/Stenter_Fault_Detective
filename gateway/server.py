"""OPC UA gateway: publishes the PLC's tags as an OPC UA address space.

    PLC (OpenPLC)  --Modbus TCP, polled-->  gateway  --OPC UA-->  Fault Detective, HMI, any OPC UA client
                   <--advice block only---           <--advice--

The gateway reads the PLC every GATEWAY_POLL_INTERVAL_S and updates one OPC UA
variable per tag (see gateway/tags.py), with a time stamp and a quality. If
the PLC cannot be read, the variables turn empty with the quality
BadCommunicationError, so no client mistakes old values for live ones.

The gateway writes only three PLC words: the Fault Detective's advice
(%MW20..%MW22). It has no way to write a PLC output or an interlock.

Security: two endpoints, "None" (for browsing with any OPC UA tool) and
Basic256Sha256 Sign & Encrypt. Anonymous clients may browse and read.
Writing advice needs the advice user name and password (from the environment).
"""

import asyncio
import hmac
import logging
import os
import socket
from datetime import datetime, timezone
from pathlib import Path

from asyncua import Node, Server, ua
from asyncua.crypto.cert_gen import dump_private_key_as_pem, generate_private_key, generate_self_signed_app_certificate
from asyncua.crypto.permission_rules import USER_TYPES, PermissionRuleset, User, UserRole
from cryptography import x509
from cryptography.hazmat.primitives.serialization import Encoding
from cryptography.x509.oid import ExtendedKeyUsageOID
from pymodbus.client import AsyncModbusTcpClient

import settings
from gateway.tags import (ADVICE_FIRST_MW, ADVICE_TAGS, BIT_BASE, DERIVED_TAGS, MW_BASE, TAGS, TEXT_TAGS,
                          UNITS, decode_all, read_ranges)

APP_URI = "urn:stenter-fault-detective:gateway"
UNITS_NAMESPACE = "http://www.opcfoundation.org/UA/units/un/cefact"
VARIANT_TYPES = {"bool": ua.VariantType.Boolean, "analog": ua.VariantType.Double,
                 "code": ua.VariantType.Int16, "text": ua.VariantType.String, "number": ua.VariantType.Double}
INITIAL_VALUES = {"bool": False, "analog": 0.0, "code": 0, "text": "", "number": 0.0}
# Text tags that follow the client's advice, not the PLC (see forward_advice)
ADVICE_TEXT_PATHS = {path for path, code_path, _ in TEXT_TAGS if code_path in ADVICE_TAGS}

log = logging.getLogger("gateway")


# --------------------------------------------------------------------------
# Who may do what
# --------------------------------------------------------------------------

class AdviceUserManager:
    """Anonymous clients get the read-only role. The advice user may also write.

    A wrong user name or password refuses the session. Without a configured
    password nobody can write.
    """

    def __init__(self, username, password):
        self.username = username
        self.password = password

    def get_user(self, iserver, username=None, password=None, certificate=None):
        if not username:
            return User(role=UserRole.Anonymous)
        if (self.password and hmac.compare_digest(username, self.username)
                and hmac.compare_digest(password or "", self.password)):
            return User(role=UserRole.User, name=username)
        return None


class ReadOnlyForAnonymous(PermissionRuleset):
    """Anonymous: browse, read and subscribe, but no write requests at all.

    Logged-in users may also write, but only to variables marked writable
    (the advice tags). Nobody may add or delete nodes.
    """

    def __init__(self):
        everything = {ua.NodeId(type_id) for type_id in USER_TYPES}
        no_writes = everything - {ua.NodeId(ua.ObjectIds.WriteRequest_Encoding_DefaultBinary),
                                  ua.NodeId(ua.ObjectIds.CallRequest_Encoding_DefaultBinary)}
        self.allowed = {UserRole.Anonymous: no_writes, UserRole.User: everything, UserRole.Admin: everything}

    def check_validity(self, user, action_type_id, body):
        return action_type_id in self.allowed[user.role]


# --------------------------------------------------------------------------
# Address space
# --------------------------------------------------------------------------

def node_id_text(path):
    """'Fan/MotorCurrent' -> 'Stenter.Section1.Fan.MotorCurrent' (string node id)."""
    return "Stenter.Section1." + path.replace("/", ".")


def unit_information(unit):
    """Engineering unit as OPC UA EUInformation (UNECE code packed into a number)."""
    code, symbol, description = UNITS[unit]
    unit_id = 0
    for character in code:
        unit_id = (unit_id << 8) + ord(character)
    return ua.EUInformation(NamespaceUri=UNITS_NAMESPACE, UnitId=unit_id,
                            DisplayName=ua.LocalizedText(symbol), Description=ua.LocalizedText(description))


async def add_variable(parent, ns, path, kind, description, analog=False):
    """Add one variable below parent. Analog values get the standard AnalogItemType."""
    name = path.split("/")[-1]
    variant_type = VARIANT_TYPES[kind]
    item = ua.AddNodesItem()
    item.RequestedNewNodeId = ua.NodeId(node_id_text(path), ns)
    item.BrowseName = ua.QualifiedName(name, ns)
    item.NodeClass = ua.NodeClass.Variable
    item.ParentNodeId = parent.nodeid
    item.ReferenceTypeId = ua.NodeId(ua.ObjectIds.HasComponent)
    item.TypeDefinition = ua.NodeId(ua.ObjectIds.AnalogItemType if analog else ua.ObjectIds.BaseDataVariableType)
    attrs = ua.VariableAttributes()
    attrs.DisplayName = ua.LocalizedText(name)
    attrs.Description = ua.LocalizedText(description)
    attrs.DataType = ua.NodeId(variant_type.value)
    attrs.Value = ua.Variant(INITIAL_VALUES[kind], variant_type)
    attrs.ValueRank = ua.ValueRank.Scalar
    attrs.AccessLevel = ua.AccessLevel.CurrentRead.mask
    attrs.UserAccessLevel = ua.AccessLevel.CurrentRead.mask
    item.NodeAttributes = attrs
    result = (await parent.session.add_nodes([item]))[0]
    result.StatusCode.check()
    return Node(parent.session, result.AddedNodeId)


async def parent_object(parts, path, section, ns):
    """The object a variable sits in (Fan, Alarms/DoorOpen, ...), made on first use."""
    folder = path.rsplit("/", 1)[0]
    if folder not in parts:
        # A folder inside a folder (Alarms/DoorOpen) sits in its own parent folder
        parent = await parent_object(parts, folder, section, ns) if "/" in folder else section
        parts[folder] = await parent.add_object(ua.NodeId(node_id_text(folder), ns),
                                                ua.QualifiedName(folder.split("/")[-1], ns))
    return parts[folder]


async def build_address_space(server):
    """Create Objects/Stenter/Section1/... Output: dict path -> (node, kind)."""
    ns = await server.register_namespace(settings.OPCUA_NAMESPACE_URI)
    stenter = await server.nodes.objects.add_object(ua.NodeId("Stenter", ns), ua.QualifiedName("Stenter", ns))
    section = await stenter.add_object(ua.NodeId("Stenter.Section1", ns), ua.QualifiedName("Section1", ns))

    # One object per machine part (Fan, HeatingZone, ...), in the order of the tag table
    parts = {}
    all_paths = ([(tag.path, tag.kind, tag.description) for tag in TAGS]
                 + [(path, "text", f"{path.split('/')[-1]} as text") for path, _, _ in TEXT_TAGS]
                 + [(path, kind, description) for path, kind, description, _ in DERIVED_TAGS])
    for path, _, _ in all_paths:
        await parent_object(parts, path, section, ns)

    nodes = {}
    tags = {tag.path: tag for tag in TAGS}
    for path, kind, description in all_paths:
        parent = await parent_object(parts, path, section, ns)
        node = await add_variable(parent, ns, path, kind, description, analog=(kind == "analog"))
        tag = tags.get(path)
        if kind == "analog":
            # Mandatory for AnalogItemType: the normal range. Optional but useful: the unit.
            await node.add_property(ua.NodeId(node_id_text(path) + ".EURange", ns), ua.QualifiedName("EURange", 0),
                                    ua.Range(Low=float(tag.eu_range[0]), High=float(tag.eu_range[1])),
                                    datatype=ua.NodeId(ua.ObjectIds.Range))
            await node.add_property(ua.NodeId(node_id_text(path) + ".EngineeringUnits", ns),
                                    ua.QualifiedName("EngineeringUnits", 0), unit_information(tag.unit),
                                    datatype=ua.NodeId(ua.ObjectIds.EUInformation))
        if path in ADVICE_TAGS:
            await node.set_writable()
        nodes[path] = (node, kind)
    return nodes


def certificate_files(cert_dir):
    """Paths of the server's private key and certificate (generated on first start)."""
    return Path(cert_dir) / "gateway_key.pem", Path(cert_dir) / "gateway_cert.der"


def ensure_certificate(cert_dir, host_names):
    """Make a private key and a self-signed certificate once, valid for one year.

    The certificate names the application URI and every host name a client may
    use to reach the gateway; clients check these. It is made again only when
    it has expired or a host name is missing.
    """
    key_file, cert_file = certificate_files(cert_dir)
    if key_file.exists() and cert_file.exists():
        cert = x509.load_der_x509_certificate(cert_file.read_bytes())
        names = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
        still_valid = cert.not_valid_after_utc > datetime.now(timezone.utc)
        if still_valid and set(host_names) <= set(names.get_values_for_type(x509.DNSName)):
            return key_file, cert_file

    Path(cert_dir).mkdir(parents=True, exist_ok=True)
    key = generate_private_key()
    key_file.write_bytes(dump_private_key_as_pem(key))
    alt_names = [x509.UniformResourceIdentifier(APP_URI)] + [x509.DNSName(name) for name in host_names]
    cert = generate_self_signed_app_certificate(
        key, APP_URI, {"commonName": "Stenter gateway (simulated machine)"}, alt_names,
        extended=[ExtendedKeyUsageOID.SERVER_AUTH, ExtendedKeyUsageOID.CLIENT_AUTH], days=365)
    cert_file.write_bytes(cert.public_bytes(encoding=Encoding.DER))
    log.info("new self-signed certificate for %s", ", ".join(host_names))
    return key_file, cert_file


async def build_server(port, endpoint_host, username, password, cert_dir):
    """Set up the OPC UA server (not started yet). Output: (server, nodes)."""
    server = Server(user_manager=AdviceUserManager(username, password))
    await server.init()
    server.set_server_name("Stenter Fault Detective OPC UA gateway (simulated machine)")
    # Clients are told to connect to endpoint_host; the server itself listens on all interfaces.
    server.set_endpoint(f"opc.tcp://{endpoint_host}:{port}/stenter/")
    server.socket_address = ("0.0.0.0", port)
    await server.set_application_uri(APP_URI)

    # Self-signed certificate, made once and kept in cert_dir (never committed).
    host_names = sorted({endpoint_host, socket.gethostname()})
    key_file, cert_file = ensure_certificate(cert_dir, host_names)
    await server.load_certificate(str(cert_file))
    await server.load_private_key(str(key_file))
    server.set_security_policy([ua.SecurityPolicyType.NoSecurity,
                                ua.SecurityPolicyType.Basic256Sha256_SignAndEncrypt],
                               permission_ruleset=ReadOnlyForAnonymous())
    server.set_identity_tokens([ua.AnonymousIdentityToken, ua.UserNameIdentityToken])

    nodes = await build_address_space(server)
    return server, nodes


# --------------------------------------------------------------------------
# PLC side (Modbus TCP)
# --------------------------------------------------------------------------

def plc_client(host, port):
    """Modbus TCP client for the PLC.

    No retries inside the client: the poll loop already asks again every
    GATEWAY_POLL_INTERVAL_S. With the default 3 retries a PLC that stopped
    answering was noticed only after about 4 s instead of about 1 s.
    """
    return AsyncModbusTcpClient(host, port=port, timeout=1, retries=0)


async def read_plc(plc):
    """Read every PLC area the tags need. Output: dict area -> dict address -> raw value."""
    raw = {}
    for area, (first, count) in read_ranges().items():
        if area == "IX":
            reply = await plc.read_discrete_inputs(BIT_BASE + first, count=count)
        elif area == "QX":
            reply = await plc.read_coils(BIT_BASE + first, count=count)
        elif area == "IW":
            reply = await plc.read_input_registers(first, count=count)
        elif area == "QW":
            reply = await plc.read_holding_registers(first, count=count)
        else:
            reply = await plc.read_holding_registers(MW_BASE + first, count=count)
        if reply.isError():
            raise ConnectionError(f"PLC read of {area} failed: {reply}")
        values = reply.bits if area in ("IX", "QX") else reply.registers
        raw[area] = {first + i: values[i] for i in range(count)}
    return raw


async def write_advice_to_plc(plc, advice_codes):
    """The gateway's only write to the PLC: the three advice words %MW20..%MW22."""
    reply = await plc.write_registers(MW_BASE + ADVICE_FIRST_MW, [code & 0xFFFF for code in advice_codes])
    if reply.isError():
        raise ConnectionError(f"PLC advice write failed: {reply}")


def valid_advice(path, value):
    """True if value is one of the known codes for this advice tag."""
    return isinstance(value, int) and not isinstance(value, bool) and value in ADVICE_TAGS[path]


# --------------------------------------------------------------------------
# The gateway loop
# --------------------------------------------------------------------------

async def publish(server, node, kind, value, status=ua.StatusCodes.Good, timestamp=None):
    data_value = ua.DataValue(ua.Variant(value, VARIANT_TYPES[kind]), StatusCode=ua.StatusCode(status),
                              SourceTimestamp=timestamp, ServerTimestamp=datetime.now(timezone.utc))
    await server.write_attribute_value(node.nodeid, data_value)


async def update_from_plc(server, nodes, plc, last_values):
    """Read the PLC once and publish every PLC value. Output: True if the PLC answered."""
    try:
        if not plc.connected:
            await plc.connect()
        values = decode_all(await read_plc(plc))
    except Exception as error:
        # OPC UA rule: a value with a Bad quality is empty, so no client can use
        # an old value by mistake. The quality says why: communication error.
        if last_values.get("_good", True):
            log.warning("PLC not readable (%s): values marked BadCommunicationError", error)
            bad = ua.DataValue(ua.Variant(), StatusCode=ua.StatusCode(ua.StatusCodes.BadCommunicationError),
                               SourceTimestamp=datetime.now(timezone.utc))
            for path, (node, kind) in nodes.items():
                if path not in ADVICE_TAGS:
                    await server.write_attribute_value(node.nodeid, bad)
        last_values["_good"] = False
        return False

    now = datetime.now(timezone.utc)
    for path, (node, kind) in nodes.items():
        if path in ADVICE_TAGS:
            continue      # written by clients, not by the PLC (see forward_advice)
        if path in ADVICE_TEXT_PATHS:
            continue      # advice texts follow the client's advice, see forward_advice
        await publish(server, node, kind, values[path], timestamp=now)
        last_values[path] = values[path]
    last_values["_good"] = True
    return True


async def forward_advice(server, nodes, plc, state):
    """Send the advice written by a client to the PLC.

    An unknown code is refused: the node goes back to the last valid value.
    The advice is sent again until the PLC's echo (%MW24..26) shows it arrived,
    so it also survives a PLC restart.
    """
    codes = []
    for path in ADVICE_TAGS:
        node, kind = nodes[path]
        value = await node.read_value()
        if not valid_advice(path, value):
            log.warning("advice %s = %r is not a known code, refused", path, value)
            value = state["advice"][path]
            await publish(server, node, kind, value, timestamp=datetime.now(timezone.utc))
        state["advice"][path] = value
        codes.append(value)

    # Texts next to the codes, for HMIs
    for text_path, code_path, names in TEXT_TAGS:
        if code_path in ADVICE_TAGS:
            node, kind = nodes[text_path]
            await publish(server, node, kind, names[state["advice"][code_path]],
                          timestamp=datetime.now(timezone.utc))

    seen = [state["last_values"].get(path + "SeenByPlc") for path in ADVICE_TAGS]
    if codes != seen and state["last_values"].get("_good", False):
        await write_advice_to_plc(plc, codes)


async def run_gateway(server, nodes, plc, poll_interval_s=settings.GATEWAY_POLL_INTERVAL_S):
    """Poll the PLC and forward advice, forever."""
    state = {"advice": {path: 0 for path in ADVICE_TAGS}, "last_values": {}}
    while True:
        if await update_from_plc(server, nodes, plc, state["last_values"]):
            try:
                await forward_advice(server, nodes, plc, state)
            except Exception as error:
                log.warning("advice not sent: %s", error)
        await asyncio.sleep(poll_interval_s)


async def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    logging.getLogger("asyncua").setLevel(logging.WARNING)
    plc_host = os.environ.get("GATEWAY_PLC_HOST", "127.0.0.1")
    plc_port = int(os.environ.get("GATEWAY_PLC_PORT", "5502"))
    port = int(os.environ.get("OPCUA_PORT", settings.OPCUA_PORT))
    server, nodes = await build_server(port,
                                       os.environ.get("OPCUA_ENDPOINT_HOST", "localhost"),
                                       os.environ.get("OPCUA_ADVICE_USER", "fault_detective"),
                                       os.environ.get("OPCUA_ADVICE_PASSWORD", ""),
                                       os.environ.get("GATEWAY_CERT_DIR", "certs"))
    plc = plc_client(plc_host, plc_port)
    async with server:
        log.info("OPC UA gateway on opc.tcp://localhost:%d/stenter/ reading the PLC at %s:%d "
                 "(simulated machine)", port, plc_host, plc_port)
        # A faster simulated clock needs faster polling to see the same detail
        await run_gateway(server, nodes, plc,
                          float(os.environ.get("GATEWAY_POLL_INTERVAL_S", settings.GATEWAY_POLL_INTERVAL_S)))


if __name__ == "__main__":
    asyncio.run(main())
