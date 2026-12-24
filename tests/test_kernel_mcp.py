"""Exercise production tools in a separate kernel without changing the Studio bootstrap."""

import asyncio
import unittest
from contextlib import asynccontextmanager

from feina.kernel import Kernel, Plugin, State
from feina.tools import Registry, Tool
from feina.tools.mcp import Connections, open_session
from tests.mcp_fixture import echo_server


class ToolsPlugin(Plugin):
    id = "tools"
    provides = (Registry,)

    async def setup(self, ctx):
        async def ping(args):
            return "pong"

        registry = Registry()
        registry.replace("system", [Tool("ping", "ping", {"type": "object"}, ping)])
        ctx.dispose(lambda: registry.remove("system"))
        ctx.provide(Registry, registry)


def connection_plugin(url, opener):
    class MCPPlugin(Plugin):
        id = "mcp"
        requires = (Registry,)
        provides = (Connections,)

        async def setup(self, ctx):
            connections = Connections(ctx.require(Registry), opener=opener)
            ctx.dispose(connections.close)
            await connections.replace({"game": url})
            ctx.provide(Connections, connections)

    return MCPPlugin


class KernelIntegration(unittest.IsolatedAsyncioTestCase):
    async def test_reload_mcp_over_local_http(self):
        active = set()

        @asynccontextmanager
        async def track(url):
            async with open_session(url) as session:
                active.add(session)
                try:
                    yield session
                finally:
                    active.remove(session)

        async def check_ready(registry):
            while "mcp.game.echo" not in registry.names():
                await asyncio.sleep(0.02)
            self.assertEqual(len(active), 1)
            self.assertEqual(registry.groups(), {"mcp.game": 1, "system": 1})
            result = await registry.invoke("mcp.game.echo", {"value": "OK"})
            self.assertIn("received OK", str(result))

        async with echo_server() as url, asyncio.timeout(20), Kernel() as kernel:
            await kernel.load(connection_plugin(url, track))
            await kernel.load(ToolsPlugin)
            first = kernel.require(Registry)
            await check_ready(first)
            await kernel.disable("mcp")
            self.assertFalse(active)
            self.assertEqual(first.names(), ("system.ping",))
            self.assertEqual(await first.invoke("system.ping", {}), "pong")
            await kernel.enable("mcp")
            await check_ready(first)
            await kernel.disable("tools")
            self.assertIs(kernel.status("mcp").state, State.WAITING)
            self.assertFalse(active)
            self.assertEqual(first.names(), ())
            await kernel.enable("tools")
            second = kernel.require(Registry)
            self.assertIsNot(first, second)
            await check_ready(second)
        self.assertEqual(second.names(), ())
        self.assertFalse(active)

    async def test_transport_failure_does_not_unload_the_plugin(self):
        failed = asyncio.Event()

        @asynccontextmanager
        async def offline(url):
            failed.set()
            raise OSError("offline")
            yield

        async with asyncio.timeout(2), Kernel() as kernel:
            await kernel.load(ToolsPlugin)
            with self.assertLogs("feina.tools.mcp", level="WARNING"):
                await kernel.load(connection_plugin("http://127.0.0.1/mcp", offline))
                await failed.wait()
            self.assertIs(kernel.status("mcp").state, State.ACTIVE)
            self.assertEqual(kernel.require(Registry).names(), ("system.ping",))
            connections = kernel.require(Connections)
            self.assertIn("离线", connections.snapshot()["game"])
            await kernel.unload("mcp")
            self.assertEqual(connections.snapshot(), {})
