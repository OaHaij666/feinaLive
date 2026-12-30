import asyncio
import json
import tempfile
import unittest
from contextlib import asynccontextmanager
from pathlib import Path
from unittest.mock import patch

import httpx

from feina.hosting.build import BUILTINS, assemble
from feina.live import Room
from feina.plugins.tools import MCPPlugin
from feina.tools.mcp import Connections

ROOT = Path(__file__).resolve().parents[1]
PORTS = {"control": 9280, "overlay": 9281, "portrait": 9282}


def by_id(snapshot):
    return {item["id"]: item for item in snapshot["items"]}


class Management(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.data = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.plan = self.data / "plugins.json"
        self.settings = self.data / "settings.json"

    @asynccontextmanager
    async def open(self):
        async with assemble(ROOT, self.data, PORTS) as app:
            self.app = app
            async with self.http("control") as client:
                self.client = client
                yield app

    def http(self, role):
        return httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.app.endpoint(role)),
            base_url=f"http://127.0.0.1:{PORTS[role]}",
        )

    async def snapshot(self):
        response = await self.client.get("/api/plugins")
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    async def change(self, name, enabled, revision=None, **extra):
        body = dict(
            enabled=enabled, revision=revision or (await self.snapshot())["revision"], **extra
        )
        return await self.client.put("/api/plugins/" + name, json=body)

    async def test_cold_start_does_not_attempt_disabled_connections(self):
        self.settings.write_text(
            json.dumps({"mcp": {"servers": {"demo": "http://127.0.0.1:1/mcp"}}})
        )
        self.plan.write_text(json.dumps({"version": 1, "disabled": ["mcp", "voice"]}))
        with patch.object(MCPPlugin, "setup", side_effect=AssertionError("must stay off")) as setup:
            async with self.open() as app:
                items = by_id(await self.snapshot())
                self.assertEqual(set(items), {p.id for p in BUILTINS} | {"environment", "gateway"})
                self.assertEqual(items["mcp"]["state"], "disabled")
                self.assertEqual(items["broadcast"]["state"], "waiting")
                self.assertEqual(items["broadcast"]["missing"], ["voice"])
                self.assertTrue(items["broadcast"]["enabled"])
                self.assertEqual(
                    set(items["tools"]["dependents"]),
                    {
                        "system-tools",
                        "avatar-tools",
                        "component-tools",
                        "mcp",
                        "actions",
                        "agent-text",
                        "agent-loop",
                        "scene",
                    },
                )
                self.assertIn("voice", items["broadcast"]["dependencies"])
                self.assertEqual(
                    items["credentials"]["affected"],
                    [
                        "embedding",
                        "text",
                        "agent-text",
                        "agent-loop",
                        "scene-agent",
                        "agent-harness",
                    ],
                )
                self.assertNotIn("mcp", items["tools"]["affected"])
                with self.assertRaises(LookupError):
                    app.kernel.require(Connections)
                setup.assert_not_called()

    async def test_manual_disable_survives_dependency_cycle_and_new_process(self):
        async with self.open():
            self.assertIn("broadcast", by_id(await self.snapshot())["credentials"]["affected"])
            await self.change("voice", False)
            await self.change("broadcast", False)
            items = by_id((await self.change("voice", True)).json())
            self.assertEqual(items["broadcast"]["state"], "disabled")
            self.assertEqual(items["voice"]["state"], "active")
        async with self.open():
            self.assertFalse(by_id(await self.snapshot())["broadcast"]["enabled"])
            result = await self.change("broadcast", True)
            self.assertEqual(by_id(result.json())["broadcast"]["state"], "active")

    async def test_live_implementation_switch_is_allowlisted_and_persistent(self):
        async with self.open() as app:
            await app.studio.switch(Room())
            old = app.studio.room
            app.studio.audio.start("current", b"test", "audio/wav", "neutral")
            app.studio.screens.values["timer"] = "10:10"
            bad = await self.change("live", True, implementation="other.module:Code")
            self.assertEqual(bad.status_code, 422)
            self.assertIs(old, app.studio.room)
            result = await self.change("live", True, implementation="rehearsal")
            self.assertEqual(result.status_code, 200, result.text)
            self.assertIsNone(old.active)
            self.assertIsNone(app.studio.audio.clip)
            self.assertFalse(app.studio.screens.values)
            self.assertIsNot(app.studio.room, old)
            self.assertEqual(by_id(result.json())["live"]["implementation"], "rehearsal")
        async with self.open():
            for platform in ("bilibili", "douyin"):
                self.assertEqual(
                    (
                        await self.client.post(
                            "/api/room", json={"platform": platform, "room": "123"}
                        )
                    ).status_code,
                    422,
                )
            self.assertEqual((await self.client.post("/api/room", json={})).status_code, 200)
            self.assertEqual(
                (await self.change("live", True, implementation="default")).status_code, 200
            )
            self.assertEqual(
                (await self.client.post("/api/room", json={"platform": "douyin"})).status_code, 200
            )

    async def test_routes_are_control_only_and_cannot_disable_the_management_plane(self):
        async with self.open():
            stamp = (await self.snapshot())["revision"]
            for role in ("portrait", "overlay"):
                async with self.http(role) as client:
                    self.assertEqual((await client.get("/api/plugins")).status_code, 404)
                    self.assertIn(
                        (
                            await client.put(
                                "/api/plugins/text", json={"revision": stamp, "enabled": False}
                            )
                        ).status_code,
                        (404, 405),
                    )
            response = await self.client.get(
                "/api/plugins", headers={"origin": "http://127.0.0.1:9281"}
            )
            self.assertEqual(response.status_code, 403)
            for name in ("environment", "gateway"):
                self.assertEqual((await self.change(name, False)).status_code, 403)
            self.assertEqual((await self.change("unknown", False)).status_code, 404)
            self.assertEqual((await self.change("tools", "false")).status_code, 422)
            self.assertFalse(self.plan.exists())

    async def test_stale_writes_and_external_edits_are_rejected(self):
        async with self.open():
            stamp = (await self.snapshot())["revision"]
            results = await asyncio.gather(
                self.change("mcp", False, stamp), self.change("voice", False, stamp)
            )
            self.assertEqual(sorted(res.status_code for res in results), [200, 409])
            self.assertEqual(len(json.loads(self.plan.read_text())["disabled"]), 1)
            self.plan.write_text('{"disabled":["avatar"]}')
            self.assertEqual((await self.change("tools", False)).status_code, 409)
            self.assertEqual(self.plan.read_text(), '{"disabled":["avatar"]}')

    async def test_invalid_plugin_file_does_not_start_services_or_leak_content(self):
        broken = '{"implementations":{"live":"private-path"}}'
        self.plan.write_text(broken)
        async with self.open():
            snapshot = await self.snapshot()
            self.assertNotIn("private-path", str(snapshot))
            self.assertTrue(snapshot["issue"])
            self.assertEqual(by_id(snapshot)["mcp"]["state"], "disabled")
            self.assertEqual((await self.change("mcp", True)).status_code, 409)
            self.assertEqual(self.plan.read_text(), broken)
            response = await self.client.post(
                "/api/plugins/restore", json={"revision": snapshot["revision"]}
            )
            self.assertEqual(response.status_code, 200, response.text)
            self.assertIsNone(response.json()["issue"])
            self.assertEqual(by_id(response.json())["mcp"]["state"], "active")
            self.assertEqual(next(self.data.glob("plugins.*.bak")).read_text(), broken)

    async def test_invalid_settings_can_be_repaired_without_discarding_valid_sections(self):
        raw = json.dumps(
            {"profile": {"name": "Keep"}, "tools": {"limit": "PRIVATE"}, "future": {"custom": 1}}
        )
        self.settings.write_text(raw)
        async with self.open() as app:
            snapshot = await self.snapshot()
            config = by_id(snapshot)["configuration"]
            self.assertEqual(config["state"], "failed")
            self.assertIn("tools", snapshot["repair"]["sections"])
            self.assertNotIn("PRIVATE", str(snapshot))
            self.assertEqual(self.settings.read_text(), raw)
            response = await self.client.post(
                "/api/plugins/repair-settings", json={"revision": snapshot["revision"]}
            )
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(app.studio.settings.store["profile"].name, "Keep")
            self.assertEqual(json.loads(self.settings.read_text())["future"], {"custom": 1})
            self.assertEqual(next(self.data.glob("settings.*.bak")).read_text(), raw)
            self.assertEqual(by_id(response.json())["tools"]["state"], "active")
            self.assertIsNone(response.json()["repair"])

    async def test_failure_is_redacted_and_retry_reactivates_waiting_plugins(self):
        from feina.plugins.models import VoicePlugin

        with patch.object(VoicePlugin, "setup", side_effect=RuntimeError("DO-NOT-EXPOSE")) as setup:
            async with self.open():
                result = await self.snapshot()
                self.assertNotIn("DO-NOT-EXPOSE", str(result))
                items = by_id(result)
                self.assertEqual(items["voice"]["state"], "failed")
                self.assertEqual(items["voice"]["error"], "RuntimeError")
                self.assertEqual(items["broadcast"]["missing"], ["voice"])
                self.assertEqual(items["text"]["state"], "active")
                self.assertEqual((await self.client.get("/api/state")).status_code, 200)
                setup.assert_awaited_once()
        async with self.open():
            await self.change("voice", False)
            with patch.object(VoicePlugin, "setup", side_effect=RuntimeError("private")):
                result = await self.change("voice", True)
                self.assertNotIn("private", result.text)
                self.assertEqual(by_id(result.json())["voice"]["state"], "failed")
            items = by_id((await self.change("voice", True)).json())
            self.assertEqual(items["voice"]["state"], "active")
            self.assertEqual(items["broadcast"]["state"], "active")

    async def test_storage_failure_does_not_touch_the_running_session(self):
        async with self.open() as app:
            original = await app.studio.switch(Room())
            with patch("feina.hosting.selection.replace", side_effect=OSError("private")):
                result = await self.change("live", False)
            self.assertEqual(result.status_code, 503)
            self.assertNotIn("private", result.text)
            self.assertEqual(app.studio.room.active, original)
            self.assertFalse(self.plan.exists())

    async def test_bad_json_backup_and_stale_repair(self):
        self.settings.write_bytes(b"{broken")
        async with self.open():
            snap = await self.snapshot()
            self.assertIsNone(snap["repair"]["sections"])
            self.settings.write_text("{}")
            stale = await self.client.post(
                "/api/plugins/repair-settings", json={"revision": snap["revision"]}
            )
            self.assertEqual(stale.status_code, 409)
            self.assertEqual(self.settings.read_text(), "{}")
            retried = await self.change("configuration", True)
            self.assertEqual(by_id(retried.json())["configuration"]["state"], "active")
            self.assertIsNone(retried.json()["repair"])

    async def test_failed_cleanup_cannot_be_retried_or_replaced(self):
        from feina.live import Session

        async with self.open():
            with patch.object(Session, "close", side_effect=RuntimeError("private")):
                # close was captured on the previous activation, so replace it first.
                await self.change("live", True, implementation="rehearsal")
                result = await self.change("live", False)
                live = by_id(result.json())["live"]
                self.assertTrue(live["blocked"])
                self.assertEqual(live["state"], "failed")
                self.assertNotIn("private", result.text)
                self.assertEqual((await self.change("live", True)).status_code, 409)
                self.assertEqual(
                    (await self.change("live", True, implementation="default")).status_code, 409
                )

    async def test_bad_selection_is_rejected_before_any_import_or_activation(self):
        from feina.hosting.selection import Selection

        for raw in (
            b"null",
            b"[]",
            b'{"version":true}',
            b'{"version":2}',
            b'{"disabled":["gateway"]}',
            b'{"disabled":["tools","tools"]}',
            b'{"disabled":[{}]}',
            b'{"disabled":[],"disabled":[]}',
            b'{"unknown":true}',
            b'{"implementations":{"text":"module:Class"}}',
        ):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                Selection.parse(raw)

    async def test_disconnected_control_request_still_finishes_committed_change(self):
        from feina.live import Session

        entered, finish = asyncio.Event(), asyncio.Event()
        original = Session.close

        async def slow_close(room):
            entered.set()
            await finish.wait()
            await original(room)

        async with asyncio.timeout(5):
            with patch.object(Session, "close", slow_close):
                async with self.open():
                    change = asyncio.create_task(
                        self.change("live", True, implementation="rehearsal")
                    )
                    try:
                        await entered.wait()
                        change.cancel()
                        await asyncio.sleep(0)
                        self.assertFalse(change.done())
                    finally:
                        finish.set()
                    with self.assertRaises(asyncio.CancelledError):
                        await change
                    self.assertEqual(self.app.studio.room.platforms, ("simulated",))
                    self.assertEqual(
                        json.loads(self.plan.read_text())["implementations"], {"live": "rehearsal"}
                    )

    async def test_management_can_change_unrelated_plugin_during_startup(self):
        from feina.plugins.models import VoicePlugin

        started, finish = asyncio.Event(), asyncio.Event()
        original = VoicePlugin.setup

        async def slow(plugin, ctx):
            started.set()
            await finish.wait()
            await original(plugin, ctx)

        async with self.open(), asyncio.timeout(5):
            await self.change("voice", False)
            with patch.object(VoicePlugin, "setup", slow):
                changing = asyncio.create_task(self.change("voice", True))
                try:
                    await started.wait()
                    snapshot = await self.snapshot()
                    self.assertEqual(by_id(snapshot)["voice"]["state"], "starting")
                    result = await self.change("library", False, revision=snapshot["revision"])
                    self.assertEqual(result.status_code, 200, result.text)
                    self.assertEqual(by_id(result.json())["library"]["state"], "disabled")
                    self.assertFalse(changing.done())
                finally:
                    finish.set()
                    await changing

    async def test_connected_overlay_receives_restored_layout_and_library(self):
        async with self.open() as app:
            studio = app.studio
            await studio.settings.update("layout", {"theme": "ocean", "items": []})
            await self.change("configuration", False)
            with studio.screens.attach(False, studio.public, studio.release) as player:
                await self.change("configuration", True)
                await self.change("library", False)
                await self.change("library", True)
                messages = []
                while not player.queue.empty():
                    messages.append(player.queue.get_nowait())
                self.assertIn({"type": "layout", "body": {"theme": "ocean", "items": []}}, messages)
                self.assertEqual(sum(p["type"] == "tracks" for p in messages), 2)
