"""Print the gateway's address space as a tree, the way an OPC UA client sees it.

Run it with the stack running:
    python -m gateway.browse
"""

import asyncio
import sys

from asyncua import Client, ua

import settings


async def describe(node):
    """One line for a variable: value, unit and whether a client may write it."""
    data_value = await node.read_data_value(raise_on_bad_status=False)
    if not data_value.StatusCode.is_good():
        text = data_value.StatusCode.name
    else:
        value = data_value.Value.Value
        text = f"{value:.2f}" if isinstance(value, float) else repr(value)
    for child in await node.get_properties():
        if (await child.read_browse_name()).Name == "EngineeringUnits":
            text += " " + (await child.read_value()).DisplayName.Text
    access = await node.read_attribute(ua.AttributeIds.AccessLevel)
    if access.Value.Value & ua.AccessLevel.CurrentWrite.mask:
        text += "   (writable: advice)"
    return text


async def print_tree(node, indent=""):
    name = (await node.read_browse_name()).Name
    if await node.read_node_class() == ua.NodeClass.Variable:
        print(f"{indent}{name} = {await describe(node)}")
        return
    print(f"{indent}{name}")
    for child in await node.get_children(refs=ua.ObjectIds.HasComponent):
        await print_tree(child, indent + "    ")


async def main(url):
    async with Client(url) as client:
        ns = await client.get_namespace_index(settings.OPCUA_NAMESPACE_URI)
        print(f"Namespace {ns}: {settings.OPCUA_NAMESPACE_URI}")
        await print_tree(client.get_node(ua.NodeId("Stenter", ns)))


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1] if len(sys.argv) > 1 else f"opc.tcp://localhost:{settings.OPCUA_PORT}/stenter/"))
