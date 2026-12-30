"""Exercise the same assembly and ASGI entry points used by run.py."""

import asyncio
import json
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx

from feina.config import Store
from feina.contracts.tools import BeforeToolExecution, ToolExecuted
from feina.hosting.build import SCHEMAS, assemble
from feina.kernel import Plugin, State
from feina.live import Room
from feina.text import Reply
from feina.tools import Tool
from tests.mcp_fixture import echo_server

ROOT = Path(__file__).resolve().parents[1]
PORTS = {"control": 9280, "overlay": 9281, "portrait": 9282}


class StudioPlugins(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.data = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.app = await self.enterAsyncContext(assemble(ROOT, self.data, PORTS))
        self.kernel = self.app.kernel
        self.s = self.app.studio
        self.client = await self.enterAsyncContext(
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=self.app.endpoint("control")),
                base_url="http://127.0.0.1:9280",
            )
        )

    async def state(self):
        response = await self.client.get("/api/state")
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    async def test_embedding_api_and_disabled_llm_configuration(self):
        from keyring.errors import NoKeyringError

        self.assertEqual(
            (await self.client.post("/api/embeddings", json={"texts": ["test"]})).status_code, 422
        )
        config = {
            "provider": "ollama",
            "url": "http://127.0.0.1:11434",
            "model": "fixture",
            "dimensions": 2,
        }
        with patch("keyring.get_password", side_effect=NoKeyringError):
            self.assertEqual(
                (await self.client.put("/api/settings/embedding", json=config)).status_code, 200
            )
            self.assertEqual((await self.client.get("/api/settings")).status_code, 200)
            transport = httpx.MockTransport(
                lambda _: httpx.Response(200, json={"embeddings": [[0, 1]]})
            )
            async with httpx.AsyncClient(transport=transport) as upstream:
                with patch.object(self.s.embedding, "client", upstream):
                    result = await self.client.post("/api/embeddings", json={"texts": ["test"]})
            self.assertEqual(result.status_code, 200, result.text)
            self.assertEqual(result.json()["vectors"], [[0, 1]])
            self.assertEqual(
                (
                    await self.client.put(
                        "/api/settings/text",
                        json={
                            "provider": "ollama",
                            "url": "http://localhost:bad/v1",
                            "model": "fixture",
                        },
                    )
                ).status_code,
                422,
            )
            llm = {"provider": "ollama", "url": "http://127.0.0.1:11434/v1", "model": "fixture"}
            self.assertEqual(
                (await self.client.put("/api/settings/text", json=llm)).status_code, 200
            )
            self.assertEqual(
                (
                    await self.client.put(
                        "/api/settings/text", json={**llm, "model": "nomic-embed-text"}
                    )
                ).status_code,
                422,
            )
            self.assertEqual(
                (
                    await self.client.put("/api/settings/text", json={"provider": "disabled"})
                ).status_code,
                200,
            )
            self.assertEqual(
                (await self.client.post("/api/generate", json={"text": "test"})).status_code, 422
            )

    async def test_settings_round_trip_and_credentials_dependencies(self):
        self.assertEqual(
            set(SCHEMAS),
            {
                "profile",
                "layout",
                "scenes",
                "tools",
                "mcp",
                "text",
                "voice",
                "avatar",
                "memory",
                "embedding",
            },
        )
        self.assertEqual(self.s.settings.store["avatar"].driver, "puppet")
        await self.s.settings.update("profile", {"name": "demo"})
        room = await self.s.switch(Room())
        first, tools, playback = self.s.model, self.s.tools, self.s.audio
        await self.kernel.disable("credentials")
        for name in ("text", "voice", "embedding", "broadcast"):
            self.assertIs(self.kernel.status(name).state, State.WAITING)
        self.assertEqual((await self.state())["session"], room)
        self.assertIs(self.s.tools, tools)
        self.assertIs(self.s.audio, playback)
        self.assertEqual(
            (await self.client.post("/api/generate", json={"text": "x"})).status_code, 503
        )
        self.assertEqual((await self.client.get("/api/settings")).status_code, 200)
        await self.kernel.enable("credentials")
        self.assertIsNot(self.s.model, first)
        self.assertTrue(first.client.is_closed)
        old = self.s.settings.store
        await self.kernel.disable("configuration")
        self.assertEqual((await self.client.get("/api/settings")).status_code, 503)
        self.assertEqual((await self.state())["session"], room)
        await self.kernel.enable("configuration")
        self.assertIsNot(self.s.settings.store, old)
        self.assertEqual(self.kernel.require(Store)["profile"].name, "demo")
        self.assertIsNot(self.s.tools, tools)

    async def test_gateway_survives_offline_tools_and_uses_new_registry(self):
        old = self.s.tools
        model = self.s.model
        model.complete = AsyncMock(return_value=Reply("ok"))
        body = {"text": "hello", "tools": ["system.time"]}
        await self.kernel.disable("tools")
        self.assertFalse((await self.state())["tools"])
        self.assertEqual((await self.client.post("/api/generate", json=body)).status_code, 503)
        self.assertEqual(
            (await self.client.post("/api/generate", json={"text": "hi"})).json(), {"text": "ok"}
        )
        self.assertEqual(
            (await self.client.post("/api/invoke/system.time", json={})).status_code, 503
        )
        await self.kernel.enable("tools")
        self.assertIsNot(self.s.tools, old)
        self.assertEqual(old.names(), ())
        self.assertEqual((await self.client.post("/api/generate", json=body)).status_code, 200)
        self.assertEqual(model.complete.call_args.args[0].tools[0].name, "system.time")
        self.assertEqual(
            (await self.client.post("/api/invoke/system.time", json={})).status_code, 200
        )

    async def test_policy_and_timeout_are_visible_at_the_manual_boundary(self):
        seen, audit = [], []

        class Policy(Plugin):
            id = "test-policy"

            async def setup(self, ctx):
                def allow(request):
                    seen.append(request.manual)
                    return request.name != "avatar.reset"

                ctx.hook(BeforeToolExecution, allow)
                ctx.on(ToolExecuted, audit.append)

        await self.kernel.load(Policy)
        blocked = await self.client.post("/api/invoke/avatar.reset", json={})
        self.assertEqual(blocked.status_code, 403)
        self.assertEqual(audit, [])
        await self.client.post("/api/invoke/system.time", json={})
        self.assertEqual(seen, [True, True])
        self.assertEqual(audit, [ToolExecuted("system.time")])
        await self.s.settings.update("tools", {"overrides": {"demo.wait": {"seconds": 0.1}}})
        self.s.tools.replace("demo", [Tool("wait", "", {}, lambda args: asyncio.sleep(5))])
        response = await self.client.post(
            "/api/invoke/demo.wait", json={"arguments": {"private": 1}}
        )
        self.assertEqual(response.status_code, 504)
        self.assertIn("结果未知", response.text)
        self.assertNotIn("private", response.text)
        self.assertEqual(audit, [ToolExecuted("system.time")])

    async def test_library_reactivation_waits_for_original_asset_reader(self):
        from feina.studio.library import Library

        original = self.kernel.require(Library)
        key = original.add("fixture.wav", b"fixture", "audio/wav")
        async with asyncio.timeout(4):
            with original.asset(key) as (path, _):
                retiring = asyncio.create_task(self.kernel.disable("library"))
                while not original._closed:
                    await asyncio.sleep(0)
                self.assertFalse(retiring.done())
                with self.assertRaises(LookupError):
                    self.kernel.require(Library)
                self.assertEqual(path.read_bytes(), b"fixture")
            await retiring
            await self.kernel.enable("library")
        current = self.kernel.require(Library)
        self.assertIsNot(current, original)
        current.delete(key)
        self.assertFalse(path.exists())

    async def test_mcp_apply_failure_reports_saved_and_effective_revisions(self):
        original = (await self.client.get("/api/settings")).json()["application"]["mcp"]
        self.assertEqual(original["state"], "applied")
        config = {"servers": {"test": "http://127.0.0.1:8000/mcp"}}
        with patch.object(self.s.mcp, "replace", side_effect=RuntimeError("fixture")):
            failed = await self.client.put("/api/settings/mcp", json=config)
        self.assertEqual(failed.status_code, 503)
        state = failed.json()["application"]
        self.assertEqual(state["state"], "failed")
        self.assertIsNone(state["applied_revision"])
        self.assertEqual(state["last_applied_revision"], original["applied_revision"])
        self.assertNotEqual(state["saved_revision"], state["last_applied_revision"])
        snapshot = (await self.client.get("/api/settings")).json()
        self.assertEqual(snapshot["current"]["mcp"], config)
        self.assertEqual(snapshot["application"]["mcp"], state)
        await self.kernel.disable("mcp")
        async with echo_server() as url:
            saved = await self.client.put("/api/settings/mcp", json={"servers": {"echo": url}})
            self.assertEqual(saved.status_code, 200)
            snapshot = (await self.client.get("/api/settings")).json()
            self.assertEqual(snapshot["application"]["mcp"]["state"], "offline")
            await self.kernel.enable("mcp")
            snapshot = (await self.client.get("/api/settings")).json()
            state = snapshot["application"]["mcp"]
            self.assertEqual(state["state"], "applied")
            self.assertEqual(state["applied_revision"], state["saved_revision"])
            await self.client.put("/api/settings/mcp", json={"servers": {}})

    async def test_mcp_settings_use_current_instance_including_offline_changes(self):
        old = self.s.mcp
        await self.kernel.disable("mcp")
        async with echo_server() as url, asyncio.timeout(15):
            await self.s.settings.update("mcp", {"servers": {"game": url}})
            self.assertEqual((await self.state())["mcp"], {})
            await self.kernel.enable("mcp")
            self.assertIsNot(self.s.mcp, old)
            while "mcp.game.echo" not in self.s.tools.names():
                await asyncio.sleep(0.02)
            reply = await self.client.post(
                "/api/invoke/mcp.game.echo", json={"arguments": {"value": "test"}}
            )
            self.assertIn("received test", reply.text)
            await self.s.settings.update("mcp", {"servers": {}})
            self.assertFalse(self.s.mcp.workers)
            self.assertFalse(old.workers)
            self.assertNotIn("mcp.game.echo", self.s.tools.names())

    async def test_component_registration_survives_registry_but_not_player(self):
        s = self.s
        item = SimpleNamespace(name="widget.ping", description="ping", parameters={})
        with s.screens.attach(False, s.public, s.release):
            s.register([item])
            for plugin in ("component-tools", "tools"):
                await self.kernel.disable(plugin)
                await self.kernel.enable(plugin)
                self.assertEqual(s.tools.groups()["ui"], 1)
            async with asyncio.timeout(3):
                call = asyncio.create_task(s.tools.invoke("ui.widget.ping", {}))
                pending = s.ui.pending
                while not pending:
                    await asyncio.sleep(0)
                stop = asyncio.create_task(self.kernel.disable("component-tools"))
                while "ui" in s.tools.groups():
                    await asyncio.sleep(0)
                s.screens.on_result(next(iter(pending)), "done", None)
                self.assertEqual(await call, "done")
                await stop
        await self.kernel.enable("component-tools")
        self.assertNotIn("ui", s.tools.groups())
        with s.screens.attach(False, s.public, s.release):
            s.register([item])
            self.assertEqual(s.tools.groups()["ui"], 1)
        self.assertNotIn("ui", s.tools.groups())

    async def test_avatar_voice_and_live_can_be_stopped_independently(self):
        s = self.s
        await s.switch(Room())
        room = s.room
        with s.screens.attach(False, s.public, s.release):
            audio, perf, old_queue = s.audio, s.perf, s.broadcast
            token = audio.start("text", b"x", "audio/wav", "happy")
            audio.report(token, 0, "playing", 0.1, 0.7)
            self.assertEqual(perf.level, 0.7)
            with s.stage.subscribe() as frames:
                await self.kernel.disable("avatar")
                self.assertIsNone(await asyncio.wait_for(frames.get(), 1))
            self.assertNotIn("avatar", s.tools.groups())
            self.assertTrue((await self.state())["avatar"]["error"])
            self.assertIs(s.audio, audio)
            self.assertIs(s.broadcast, old_queue)
            self.assertEqual(perf.level, 0)
            await self.kernel.enable("avatar")
            audio.report(token, 1, "playing", 0.2, 0.6)
            self.assertIs(s.perf, perf)
            self.assertEqual(perf.level, 0.6)
            self.assertEqual(s.tools.groups()["avatar"], 2)
            await self.kernel.disable("voice")
            self.assertIsNone(audio.clip)
            self.assertIsNone(audio.on_terminal)
            self.assertEqual((await self.state())["queue"]["items"], [])
            await self.kernel.enable("voice")
            self.assertIsNot(s.broadcast, old_queue)
            self.assertIs(room, s.room)
            await self.kernel.disable("live")
            self.assertIsNone(room.active)
            self.assertIsNone((await self.state())["session"])
            await self.kernel.enable("live")
            self.assertIsNot(s.room, room)
            self.assertIsNone(s.room.active)

    async def test_gateway_withdrawal_is_reversible_without_replacing_services(self):
        tools = self.s.tools
        await self.kernel.disable("gateway")
        self.assertEqual((await self.client.get("/api/state")).status_code, 503)
        await self.kernel.enable("gateway")
        self.assertIs(self.s.tools, tools)
        self.assertEqual((await self.state())["ports"], PORTS)

    async def test_invalid_configuration_does_not_leak_bootstrap_resources(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)
            (path / "settings.json").write_text(json.dumps({"tools": {"limit": 0}}))
            with self.assertRaises(ValueError):
                async with assemble(ROOT, path, PORTS, recover=False):
                    self.fail("must reject malformed settings")

    async def test_provider_waits_for_an_existing_request_but_rejects_new_calls(self):
        entered, release = asyncio.Event(), asyncio.Event()
        model = self.s.model

        async def complete(request):
            entered.set()
            await release.wait()
            return Reply("ok")

        async with asyncio.timeout(4):
            with patch("feina.text.Generation.complete", side_effect=complete):
                call = asyncio.create_task(self.s.generate("one"))
                await entered.wait()
                stop = asyncio.create_task(self.kernel.disable("text"))
                try:
                    while self.kernel.status("text").state is State.ACTIVE:
                        await asyncio.sleep(0)
                    self.assertFalse(stop.done())
                    self.assertFalse(model.client.is_closed)
                    self.assertEqual(
                        (await self.client.post("/api/generate", json={"text": "two"})).status_code,
                        503,
                    )
                finally:
                    release.set()
                self.assertEqual(await call, "ok")
                await stop
                self.assertTrue(model.client.is_closed)
                with self.assertRaises(RuntimeError):
                    await model.generate("stale")
                await self.kernel.enable("text")
                self.assertIsNot(model, self.s.model)

    async def test_gateway_closes_connected_websocket_and_reconnects(self):
        scope = dict(
            type="websocket",
            scheme="ws",
            path="/stream",
            root_path="",
            query_string=b"",
            headers=[(b"host", b"127.0.0.1:9281")],
        )
        endpoint = self.app.endpoint("overlay")
        async with asyncio.timeout(5):
            for _ in range(2):
                received, sent = asyncio.Queue(), asyncio.Queue()
                received.put_nowait({"type": "websocket.connect"})
                task = asyncio.create_task(endpoint(scope.copy(), received.get, sent.put))
                try:
                    self.assertEqual((await sent.get())["type"], "websocket.accept")
                    self.assertTrue(json.loads((await sent.get())["text"])["body"]["owner"])
                    declaration = dict(name="widget.ping", description="demo", parameters={})
                    received.put_nowait(
                        {
                            "type": "websocket.receive",
                            "text": json.dumps({"type": "tools", "body": [declaration]}),
                        }
                    )
                    while "ui" not in self.s.tools.groups():
                        await asyncio.sleep(0)
                    await self.kernel.disable("tools")
                    await self.kernel.enable("tools")
                    self.assertEqual(self.s.tools.groups()["ui"], 1)
                    await self.kernel.disable("gateway")
                    self.assertEqual(self.s.screens.players, [])
                    self.assertNotIn("ui", self.s.tools.groups())
                    await task
                    close = await sent.get()
                    while close["type"] == "websocket.send":
                        close = await sent.get()
                    self.assertEqual(close["code"], 1012)
                    await self.kernel.enable("gateway")
                finally:
                    task.cancel()
                    await asyncio.gather(task, return_exceptions=True)

    async def test_retirement_failure_locks_out_duplicate_tool_provider(self):
        release = asyncio.Event()
        started = asyncio.Event()

        async def ignore_cancel(args):
            started.set()
            try:
                await asyncio.Future()
            except asyncio.CancelledError:
                await release.wait()

        old = self.s.tools
        await self.s.settings.update("tools", {"overrides": {"demo.wait": {"seconds": 0.1}}})
        old.replace("demo", [Tool("wait", "", {}, ignore_cancel)])
        async with asyncio.timeout(4):
            try:
                call = asyncio.create_task(self.client.post("/api/invoke/demo.wait", json={}))
                await started.wait()
                with self.assertRaises(ExceptionGroup):
                    await self.kernel.disable("tools")
                self.assertEqual((await call).status_code, 504)
                self.assertIs(self.kernel.status("tools").state, State.FAILED)
                with self.assertRaisesRegex(RuntimeError, "cleanup failed"):
                    await self.kernel.enable("tools")
                self.assertFalse((await self.state())["tools"])
            finally:
                release.set()
                await old.execution.drain()

    async def test_registry_shutdown_stops_admissions_while_other_groups_drain(self):
        entered, release = asyncio.Event(), asyncio.Event()

        async def run(args):
            entered.set()
            await release.wait()

        async with asyncio.timeout(4):
            registry = self.s.tools
            registry.replace("avatar", [Tool("wait", "", {}, run)])
            call = asyncio.create_task(registry.invoke("avatar.wait", {}))
            await entered.wait()
            stop = asyncio.create_task(self.kernel.disable("tools"))
            try:
                while "avatar" in registry.groups():
                    await asyncio.sleep(0)
                self.assertFalse(stop.done())
                response = await self.client.post("/api/invoke/system.time", json={})
                self.assertEqual(response.status_code, 503)
            finally:
                release.set()
                await call
                await stop

    async def test_retiring_renderer_waits_for_native_work(self):
        started = asyncio.Event()
        release = threading.Event()
        loop = asyncio.get_running_loop()

        def factory():
            loop.call_soon_threadsafe(started.set)
            release.wait(3)
            return None

        old = self.s.stage
        from feina.avatar.drivers import Driver

        old.drivers.register(Driver("test", "Fixture", "puppet.js", factory))
        await self.s.settings.update("avatar", {"driver": "test"})
        async with asyncio.timeout(5):
            with old.subscribe() as frames:
                try:
                    await started.wait()
                    stop = asyncio.create_task(self.kernel.disable("avatar"))
                    while await frames.get() is not None:
                        pass
                    self.assertFalse(stop.done())
                finally:
                    release.set()
                await stop
            self.assertIsNone(old.native)
            self.assertIsNone(old.renderer)
            await self.kernel.enable("avatar")
            self.assertIsNot(old, self.s.stage)

    async def test_invalid_offline_component_declaration_cannot_break_recovery(self):
        s = self.s
        with s.screens.attach(False, s.public, s.release):
            await self.kernel.disable("tools")
            item = SimpleNamespace(name="widget.ping", description="ping", parameters={})
            s.register([item])
            with self.assertRaises(ValueError):
                s.register([item, item])
            await self.kernel.enable("tools")
            self.assertEqual(s.tools.groups()["ui"], 1)

    async def test_default_graph_restarts_every_builtin_and_has_no_duplicate_tasks(self):
        from feina.hosting.build import BUILTINS

        names = [plugin.id for plugin in BUILTINS]
        for name in names:
            with self.subTest(plugin=name):
                await self.kernel.disable(name)
                self.assertIs(self.kernel.status(name).state, State.DISABLED)
                await self.state()
                await self.kernel.enable(name)
                for expected in names:
                    self.assertIs(self.kernel.status(expected).state, State.ACTIVE)
                self.assertEqual(self.s.tools.groups(), {"system": 1, "avatar": 2})
                tasks = [t.get_name() for t in asyncio.all_tasks()]
                for worker in ("avatar", "playout"):
                    self.assertEqual(tasks.count(worker), 1)

    async def test_stream_and_single_response_report_unknown_timeout_without_retry(self):
        model = self.s.model
        model.complete = AsyncMock(side_effect=httpx.ReadTimeout("private"))
        response = await self.client.post("/api/generate", json={"text": "hi"})
        self.assertEqual(response.status_code, 504)
        self.assertIn("结果未知", response.text)
        self.assertNotIn("private", response.text)
        model.complete.assert_awaited_once()

        async def stream(request):
            yield "part"
            raise httpx.ReadTimeout("private")

        model.stream = stream
        response = await self.client.post("/api/generate/stream", json={"text": "hi"})
        packets = [json.loads(line) for line in response.text.splitlines()]
        self.assertEqual(packets[0], {"delta": "part"})
        self.assertIn("结果未知", packets[-1]["error"])
        self.assertNotIn("private", response.text)
        self.assertNotIn("done", packets[-1])
