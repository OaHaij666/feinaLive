"""Exercise production tools in a separate kernel without changing the Studio bootstrap."""

import asyncio
import unittest
from contextlib import asynccontextmanager

from feina.contracts.tools import BeforeToolExecution, ToolExecuted, ToolRequest
from feina.kernel import Context, Kernel, Plugin, State
from feina.tools import Registry, Tool
from feina.tools.mcp import Connections, open_session
from feina.tools.policy import Rule, Rules
from tests.mcp_fixture import echo_server


class CheckedCalls:
    """Test assembly. The underlying Registry always applies its own execution rules."""

    def __init__(self, ctx: Context, registry: Registry):
        self.ctx = ctx
        self.registry = registry

    async def invoke(self, name, args, *, manual=False):
        if not await self.ctx.check(BeforeToolExecution, ToolRequest(name, manual)):
            raise PermissionError("plugin policy denied")
        result = await self.registry.invoke(name, args, manual=manual)
        await self.ctx.emit(ToolExecuted(name))
        return result


class AuditLog(list[ToolExecuted]):
    pass


class AuditPlugin(Plugin):
    id = "audit"
    provides = (AuditLog,)

    async def setup(self, ctx):
        history = AuditLog()
        ctx.on(ToolExecuted, history.append)
        ctx.provide(AuditLog, history)


class PolicyPlugin(Plugin):
    id = "policy"

    async def setup(self, ctx):
        ctx.hook(BeforeToolExecution, self.allow, priority=100)

    def allow(self, request: ToolRequest) -> bool:
        return request.manual or not request.name.startswith("mcp.")


class ToolsPlugin(Plugin):
    id = "tools"
    provides = (Registry, CheckedCalls)
    rules = Rules

    async def setup(self, ctx):
        async def ping(args):
            return "pong"

        registry = Registry(self.rules)
        registry.replace("system", [Tool("ping", "ping", {"type": "object"}, ping)])
        ctx.dispose(lambda: registry.remove("system"))
        ctx.provide(Registry, registry)
        ctx.provide(CheckedCalls, CheckedCalls(ctx, registry))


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

    async def test_mcp_consumes_policy_before_execution_and_audits_only_success(self):
        class RestrictedTools(ToolsPlugin):
            @staticmethod
            def rules():
                return Rules(overrides={"system.ping": Rule(access="disabled")})

        async with echo_server() as url, asyncio.timeout(20), Kernel() as kernel:
            await kernel.load(RestrictedTools)
            await kernel.load(connection_plugin(url, open_session))
            await kernel.load(AuditPlugin)
            await kernel.load(PolicyPlugin)
            directory = kernel.require(Registry)
            invoke = kernel.require(CheckedCalls).invoke
            audit = kernel.require(AuditLog)
            name = "mcp.game.echo"
            while name not in directory.names():
                await asyncio.sleep(0.02)

            with self.assertRaises(PermissionError):
                await invoke(name, {"value": "blocked"})
            self.assertEqual(directory.status()["recent"], [])
            with self.assertRaises(ValueError):
                await invoke("system.ping", {}, manual=True)
            with self.assertRaises(ValueError):
                await invoke(name, {}, manual=True)
            self.assertEqual(audit, [])

            answer = await invoke(name, {"value": "private"}, manual=True)
            self.assertIn("received private", str(answer))
            self.assertEqual(audit, [ToolExecuted(name)])
            self.assertNotIn("private", repr(audit))
            await kernel.disable("policy")
            await invoke(name, {"value": "automatic"})
            self.assertEqual(len(audit), 2)
            await kernel.enable("policy")
            with self.assertRaises(PermissionError):
                await invoke(name, {"value": "blocked again"})
            await kernel.unload("audit")
            await invoke(name, {"value": "manual"}, manual=True)
            self.assertEqual(len(audit), 2)
            self.assertEqual(kernel.listeners(ToolExecuted), ())
            self.assertEqual([x.plugin_id for x in kernel.hooks(BeforeToolExecution)], ["policy"])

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
