"""Run the built-in plugin definitions against local MCP, with test-only policy and audit."""

import asyncio
import unittest
from contextlib import asynccontextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from feina.config import Store
from feina.contracts.tools import BeforeToolExecution, ToolCalls, ToolExecuted, ToolRequest
from feina.kernel import Kernel, Plugin, State
from feina.plugins.base import Configuration, environment, schemas_for
from feina.plugins.tools import MCPPlugin, SystemTools, ToolsPlugin
from feina.tools import Registry
from feina.tools.mcp import Connections, open_session
from tests.mcp_fixture import echo_server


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


async def configure(kernel, base, url, opener, *, disabled=False):
    class Connection(MCPPlugin):
        pass

    Connection.opener = staticmethod(opener)
    await kernel.load(Configuration)
    await kernel.load(environment(base, base, {}, schemas_for([ToolsPlugin, MCPPlugin])))
    store = kernel.require(Store)
    store.replace("mcp", {"servers": {"game": url}})
    if disabled:
        store.replace("tools", {"overrides": {"system.time": {"access": "disabled"}}})
    await kernel.load(Connection)
    await kernel.load(SystemTools)
    await kernel.load(ToolsPlugin)


class KernelIntegration(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.base = Path(self.enterContext(TemporaryDirectory()))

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
            await configure(kernel, self.base, url, track)
            first = kernel.require(Registry)
            await check_ready(first)
            await kernel.disable("mcp")
            self.assertFalse(active)
            self.assertEqual(first.names(), ("system.time",))
            self.assertIn("local", await first.invoke("system.time", {}))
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
        async with echo_server() as url, asyncio.timeout(20), Kernel() as kernel:
            await configure(kernel, self.base, url, open_session, disabled=True)
            await kernel.load(AuditPlugin)
            await kernel.load(PolicyPlugin)
            directory = kernel.require(Registry)
            invoke = kernel.require(ToolCalls).invoke
            audit = kernel.require(AuditLog)
            name = "mcp.game.echo"
            while name not in directory.names():
                await asyncio.sleep(0.02)

            with self.assertRaises(PermissionError):
                await invoke(name, {"value": "blocked"})
            self.assertEqual(directory.status()["recent"], [])
            with self.assertRaises(ValueError):
                await invoke("system.time", {}, manual=True)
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
            with self.assertLogs("feina.tools.mcp", level="WARNING"):
                await configure(kernel, self.base, "http://127.0.0.1/mcp", offline)
                await failed.wait()
            self.assertIs(kernel.status("mcp").state, State.ACTIVE)
            self.assertEqual(kernel.require(Registry).names(), ("system.time",))
            connections = kernel.require(Connections)
            self.assertIn("离线", connections.snapshot()["game"])
            await kernel.unload("mcp")
            self.assertEqual(connections.snapshot(), {})

    async def test_disconnect_retry_never_replays_or_duplicates(self):
        opened = calls = active = 0
        disconnect, offline, reconnect = asyncio.Event(), asyncio.Event(), asyncio.Event()

        class Session:
            async def list_tools(self, cursor):
                if opened == 1 and disconnect.is_set():
                    raise OSError("lost")
                tool = SimpleNamespace(name="echo", description="echo", inputSchema={})
                return SimpleNamespace(tools=[tool], nextCursor=None)

            async def call_tool(self, tool, arguments):
                nonlocal calls
                calls += 1
                return SimpleNamespace(isError=False, model_dump=lambda **kw: {"reply": calls})

        @asynccontextmanager
        async def connect(url):
            nonlocal opened, active
            opened += 1
            if opened == 2:
                offline.set()
                await reconnect.wait()
            active += 1
            try:
                yield Session()
            finally:
                active -= 1

        async def ready():
            while not registry.names():
                await asyncio.sleep(0.005)
            self.assertEqual(registry.groups(), {"mcp.game": 1})
            self.assertEqual(active, 1)

        registry = Registry()
        group = Connections(registry, connect, refresh=0.02, retry=0.01)
        async with asyncio.timeout(3):
            try:
                await group.replace({"game": "http://127.0.0.1/mcp"})
                await ready()
                await registry.invoke("mcp.game.echo", {})
                disconnect.set()
                await offline.wait()
                self.assertFalse(registry.names())
                self.assertEqual(active, 0)
                reconnect.set()
                await ready()
                self.assertEqual(calls, 1)
                self.assertEqual(len(group.workers), 1)
            finally:
                await group.close()
            self.assertEqual(active, 0)
            with self.assertRaises(RuntimeError):
                await group.replace({})

    async def test_unchanged_refresh_keeps_authorized_tool_but_changed_schema_does_not(self):
        authorized, proceed = asyncio.Event(), asyncio.Event()
        schema = {}
        inventory = asyncio.Queue()
        dispatched = []

        async def authorize(*args):
            authorized.set()
            await proceed.wait()
            return True

        class Remote:
            async def list_tools(self, cursor):
                declaration = SimpleNamespace(name="echo", description="echo", inputSchema=schema)
                inventory.put_nowait(schema)
                return SimpleNamespace(tools=[declaration], nextCursor=None)

            async def call_tool(self, tool, arguments):
                dispatched.append(tool)
                return SimpleNamespace(isError=False, model_dump=lambda **kw: {"ok": True})

        @asynccontextmanager
        async def connect(url):
            yield Remote()

        registry = Registry(allow=authorize)
        connections = Connections(registry, connect, refresh=0.02)
        async with asyncio.timeout(4):
            await connections.replace({"fixture": "http://127.0.0.1/mcp"})
            try:
                await inventory.get()
                for changed in (False, True):
                    authorized.clear()
                    proceed.clear()
                    call = asyncio.create_task(registry.invoke("mcp.fixture.echo", {}))
                    await authorized.wait()
                    if changed:
                        schema = {"type": "object", "additionalProperties": False}
                    while await inventory.get() is not schema:
                        pass
                    proceed.set()
                    if changed:
                        with self.assertRaisesRegex(ValueError, "工具不可用"):
                            await call
                    else:
                        self.assertEqual(await call, {"ok": True})
                self.assertEqual(dispatched, ["echo"])
            finally:
                proceed.set()
                await connections.close()

    async def test_stop_unpublishes_then_waits_for_in_flight_mcp(self):
        started, finish = asyncio.Event(), asyncio.Event()
        sent = []

        class Remote:
            async def list_tools(self, cursor):
                tool = SimpleNamespace(name="echo", description="echo", inputSchema={})
                return SimpleNamespace(tools=[tool], nextCursor=None)

            async def call_tool(self, tool, arguments):
                started.set()
                sent.append(tool)
                await finish.wait()
                return SimpleNamespace(isError=False, model_dump=lambda **kw: {"ok": True})

        @asynccontextmanager
        async def connect(url):
            yield Remote()

        async with asyncio.timeout(3), Kernel() as kernel:
            await configure(kernel, self.base, "http://127.0.0.1/mcp", connect)
            registry = kernel.require(Registry)
            await kernel.load(AuditPlugin)
            name = "mcp.game.echo"
            while name not in registry.names():
                await asyncio.sleep(0)
            call = asyncio.create_task(registry.invoke(name, {}))
            await started.wait()
            stop = asyncio.create_task(kernel.disable("mcp"))
            while name in registry.names():
                await asyncio.sleep(0)
            self.assertFalse(stop.done())
            with self.assertRaises(ValueError):
                await registry.invoke(name, {})
            finish.set()
            await stop
            self.assertEqual(await call, {"ok": True})
            self.assertEqual(kernel.require(AuditLog), [ToolExecuted(name)])
            await kernel.enable("mcp")
            self.assertEqual(sent, ["echo"])
