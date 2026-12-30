import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx

from feina.hosting.build import assemble
from feina.live import Message, Room
from feina.text import Proposal, Reply
from feina.tools import Tool
from tests.mcp_fixture import echo_server
from tests.test_activities import until

ROOT = Path(__file__).resolve().parents[1]
PORTS = {"control": 9280, "overlay": 9281, "portrait": 9282}


class Show(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.data = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.app = await self.enterAsyncContext(assemble(ROOT, self.data, PORTS))
        self.s = self.app.studio
        self.client = await self.enterAsyncContext(
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=self.app.endpoint("control")),
                base_url="http://127.0.0.1:9280",
            )
        )

    async def post(self, path, **body):
        response = await self.client.post("/api/activities/" + path, json=body)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    async def test_room_switch_failure_withdraws_old_output(self):
        room = await self.s.switch(Room())
        self.s.audio.start("上一场", b"test", "audio/wav", "neutral")
        self.s.screens.values["timer"] = "10:00"
        with patch.object(
            self.s.director, "stop", new=AsyncMock(side_effect=RuntimeError("fixture"))
        ):
            result = await self.client.post("/api/room", json={"room": "new"})
        self.assertEqual(result.status_code, 422)
        self.assertIsNone((await self.client.get("/api/state")).json()["session"])
        self.assertIsNone(self.s.audio.clip)
        self.assertFalse(self.s.screens.values)
        self.assertEqual(
            (
                await self.client.post(
                    f"/api/room/{room['id']}/events",
                    json={"user": "旧观众", "text": "旧消息"},
                )
            ).status_code,
            422,
        )
        self.assertEqual(
            (await self.client.post("/api/room", json={"room": "new"})).status_code, 200
        )

    async def test_offline_room_activation_and_stop(self):
        self.s.model.complete = AsyncMock(side_effect=AssertionError("no cloud"))
        room = await self.s.switch(Room())
        state = await self.post("start", mode="rehearsal", game=True)
        run = state["run"]
        await until(lambda: self.s.director.snapshot()["lines"])
        await self.post("control", run=run, target="game", action="pause")
        self.s.inject(room["id"], Message(kind="gift", user="Alice", text="灯牌"))
        await until(lambda: any("Alice" in r["text"] for r in self.s.director.snapshot()["lines"]))
        self.assertEqual(self.s.director.snapshot()["activities"]["game"]["state"], "paused")
        await self.post("control", run=run, target="game", action="resume")
        await self.post("stop", run=run)
        self.assertIsNone(self.s.director.snapshot()["run"])
        self.s.model.complete.assert_not_awaited()
        again = await self.post("start", mode="rehearsal")
        self.assertNotEqual(run, again["run"])
        self.assertNotEqual(
            (await self.client.post("/api/activities/stop", json={"run": run})).status_code, 200
        )
        await self.app.kernel.disable("tools")
        self.assertEqual((await self.client.get("/api/activities")).status_code, 503)
        await self.app.kernel.enable("tools")
        self.assertIsNone(self.s.director.snapshot()["run"])

    async def test_scopes_memory_and_mcp(self):
        await self.s.settings.update(
            "text", {"provider": "custom", "url": "http://127.0.0.1:9911/v1", "model": "fixture"}
        )
        response = await self.client.put(
            "/api/settings/memory", json={"characters": {"飞娜": "prefers tea"}}
        )
        self.assertEqual(response.status_code, 200, response.text)
        async with echo_server() as url:
            await self.s.mcp.replace({"local": url})
            await until(lambda: "mcp.local.echo" in self.s.tools.names())
            requests = []

            async def decide(req):
                requests.append(req)
                if req.tools:
                    if not req.batches:
                        return Reply("", (Proposal("1", "mcp.local.echo", {"value": "private"}),))
                    return Reply(
                        json.dumps({"report": "success", "delivery": "proactive", "next": "finish"})
                    )
                return Reply(
                    json.dumps({"say": "OK" if "success" in req.messages[-1].text else ""})
                )

            self.s.model.complete = decide
            state = await self.post("start", mode="model", game=True, game_tools=["mcp.local.echo"])
            await until(
                lambda: any(line["text"] == "OK" for line in self.s.director.snapshot()["lines"])
            )
            self.assertTrue(
                any(
                    r.batches and "received private" in r.batches[0].results[0].result
                    for r in requests
                )
            )
            self.assertTrue(all("prefers tea" in r.system for r in requests if not r.tools))
            self.assertNotIn("private", repr(self.s.director.snapshot()))
            await self.post("stop", run=state["run"])
            await self.s.mcp.replace({})

    async def test_rehearsal_survives_without_model_bridge(self):
        await self.app.kernel.disable("text")
        self.assertEqual(self.app.kernel.status("scene").state.value, "active")
        self.assertEqual(self.app.kernel.status("scene-agent").state.value, "waiting")
        result = await self.post("start", mode="rehearsal", game=True)
        self.assertTrue(result["run"])
        await self.post("stop", run=result["run"])

    async def test_hallucinated_call_is_denied_before_any_execution(self):
        await self.s.settings.update(
            "text", {"provider": "custom", "url": "http://127.0.0.1:9911/v1", "model": "fixture"}
        )
        tool = AsyncMock(return_value="ok")
        self.s.tools.replace("mcp.local", [Tool("hidden", "hidden", {"type": "object"}, tool)])
        self.s.model.complete = AsyncMock(
            return_value=Reply("", (Proposal("x", "mcp.local.hidden", {}),))
        )
        await self.post("start", mode="model")
        await until(lambda: self.s.director.snapshot()["activities"]["host"]["state"] == "failed")
        tool.assert_not_awaited()
        self.assertEqual(self.s.model.complete.await_count, 1)

    async def test_platform_ingress_and_manual_notes(self):
        room = await self.s.switch(Room())
        state = await self.post("start", game=True)
        await until(lambda: self.s.director.snapshot()["activities"]["host"]["steps"] > 0)
        await self.app.kernel.disable("text")
        self.assertEqual(self.s.director.snapshot()["run"], state["run"])
        # Same entry as a connector, without using the simulated HTTP endpoint.
        event = Message(kind="chat", user="新观众", text="你好", event_id="same")
        self.assertTrue(self.s.room.accept(room["id"], event))
        self.assertFalse(self.s.room.accept(room["id"], event))
        await until(
            lambda: any("新观众" in line["text"] for line in self.s.director.snapshot()["lines"])
        )
        await self.post("message", run=state["run"], target="host", text="提示一下")
        await until(
            lambda: any("留意" in line["text"] for line in self.s.director.snapshot()["lines"])
        )
        await self.s.switch(Room(room="换场"))
        self.assertIsNone(self.s.director.snapshot()["run"])

    async def test_host_suggestion_reaches_private_player_and_turns_are_bounded(self):
        await self.s.settings.update(
            "text", {"provider": "custom", "url": "http://127.0.0.1:9911/v1", "model": "fixture"}
        )
        self.s.tools.replace("mcp.demo", [Tool("play", "play", {"type": "object"}, AsyncMock())])
        requests = []

        async def decide(req):
            if not req.tools:
                return Reply('{"suggest":"试试防守"}')
            requests.append(req.messages[-1].text)
            return Reply('{"next":"continue"}')

        self.s.model.complete = decide
        await self.post(
            "start",
            mode="model",
            game=True,
            game_tools=["mcp.demo.play"],
            goal="到达终点",
            game_seconds=1,
            turns=2,
        )
        await until(lambda: self.s.director.snapshot()["activities"]["game"]["state"] == "finished")
        self.assertTrue(any("试试防守" in m for m in requests))
        self.assertTrue(any("到达终点" in m for m in requests))
        self.assertLessEqual(self.s.director.snapshot()["activities"]["game"]["steps"], 2)

    async def test_notes_compare_and_clear_and_invalid_start(self):
        note = dict(character="飞娜", expected="", notes="偏爱晴天")
        await self.post("memory", **note)
        stale = await self.client.post("/api/activities/memory", json=note)
        self.assertNotEqual(stale.status_code, 200)
        await self.post("memory", character="飞娜", expected="偏爱晴天", notes="")
        bad = await self.client.post("/api/activities/start", json={"mode": "model", "game": True})
        self.assertEqual(bad.status_code, 422)
        self.assertIsNone(self.s.director.snapshot()["run"])

    async def test_rehearsal_runs_without_tts_or_game_plugin(self):
        await self.app.kernel.disable("voice")
        await self.app.kernel.disable("game-activity")
        result = await self.post("start")
        await until(lambda: self.s.director.snapshot()["lines"])
        self.assertEqual(set(result["activities"]), {"host"})
        await self.app.kernel.disable("host-activity")
        self.assertIsNone(self.s.director.snapshot()["run"])

    async def test_idle_game_through_real_local_mcp(self):
        from scripts.star_map import game_server
        from tests.mcp_fixture import serve_mcp

        await self.s.settings.update(
            "text", {"provider": "custom", "url": "http://127.0.0.1:9911/v1", "model": "fixture"}
        )
        seen = []

        async def model(req):
            if not req.tools:
                return Reply(
                    json.dumps({"say": "星图完成！" if "返航成功" in req.messages[-1].text else ""})
                )
            if not req.batches:
                return Reply("", (Proposal("scan", "mcp.stars.scan", {}),))
            result = json.loads(req.batches[-1].results[0].result)["structuredContent"]
            if len(req.batches) == 1:
                target = next(
                    (place for place in result["routes"] if place in result["missing"]), "港口"
                )
                return Reply(
                    "",
                    (
                        Proposal(
                            "move",
                            "mcp.stars.fly",
                            {"destination": target, "revision": result["revision"]},
                        ),
                    ),
                )
            seen.append(result["location"])
            if result["status"] == "won":
                return Reply(
                    '{"report":"返航成功","delivery":"proactive","next":"finish","event":"victory"}'
                )
            return Reply('{"next":"continue","delivery":"silent"}')

        self.s.model.complete = model
        async with serve_mcp(game_server()) as url:
            await self.s.mcp.replace({"stars": url})
            try:
                await until(lambda: "mcp.stars.fly" in self.s.tools.names())
                state = await self.post(
                    "start",
                    mode="model",
                    game=True,
                    game_tools=["mcp.stars.scan", "mcp.stars.fly"],
                    game_seconds=1,
                )
                async with asyncio.timeout(9):
                    while self.s.director.snapshot()["activities"]["game"]["state"] == "running":
                        await asyncio.sleep(0.05)
                self.assertEqual(len(seen), 3)
                self.assertEqual(seen[-1], "港口")
                await until(
                    lambda: any(
                        item["text"] == "星图完成！" for item in self.s.director.snapshot()["lines"]
                    )
                )
                stale = await self.s.calls.invoke(
                    "mcp.stars.fly", {"destination": "港口", "revision": 0}
                )
                self.assertEqual(stale["structuredContent"]["revision"], 3)
                await self.post("stop", run=state["run"])
            finally:
                await self.s.mcp.replace({})

    async def test_stop_waits_for_sent_game_action_and_rejects_late_report(self):
        await self.s.settings.update(
            "text", {"provider": "custom", "url": "http://127.0.0.1:9911/v1", "model": "fixture"}
        )
        started, release = asyncio.Event(), asyncio.Event()

        async def play(args):
            started.set()
            await release.wait()
            return "done"

        self.s.tools.replace("mcp.local", [Tool("play", "play", {"type": "object"}, play)])

        async def decide(req):
            if not req.tools:
                return Reply('{"say":"收到"}')
            if req.batches:
                raise AssertionError("late result")
            return Reply("", (Proposal("x", "mcp.local.play", {}),))

        self.s.model.complete = decide
        state = await self.post("start", mode="model", game=True, game_tools=["mcp.local.play"])
        await asyncio.wait_for(started.wait(), 2)
        try:
            await self.post("message", run=state["run"], target="host", text="test")
            await until(lambda: len(self.s.director.snapshot()["lines"]) >= 2)
            task = asyncio.create_task(self.post("stop", run=state["run"]))
            await asyncio.sleep(0.04)
            self.assertFalse(task.done())
        finally:
            release.set()
        await asyncio.wait_for(task, 2)
        self.assertFalse(self.s.director.snapshot()["run"])

    async def test_unknown_game_result_locks_until_explicit_confirmation(self):
        await self.s.settings.update(
            "text", {"provider": "custom", "url": "http://127.0.0.1:9911/v1", "model": "fixture"}
        )
        play = AsyncMock(side_effect=TimeoutError)
        self.s.tools.replace("mcp.local", [Tool("play", "play", {"type": "object"}, play)])

        async def model(req):
            if not req.tools:
                return Reply('{"say":""}')
            return Reply("", (Proposal("x", "mcp.local.play", {}),))

        self.s.model.complete = model
        state = await self.post("start", mode="model", game=True, game_tools=["mcp.local.play"])
        await until(lambda: self.s.director.snapshot()["activities"]["game"]["state"] == "failed")
        self.assertEqual(self.s.director.snapshot()["blocked"], ["game"])
        denied = await self.client.post(
            "/api/activities/control", json=dict(run=state["run"], target="game", action="start")
        )
        self.assertEqual(denied.status_code, 422)
        restored = await self.post("confirm", resource="game")
        self.assertEqual(restored["blocked"], [])
        play.assert_awaited_once()

    async def test_optional_links_detach_during_rehearsal(self):
        state = await self.post("start", game=True)
        await until(lambda: self.s.director.snapshot()["activities"]["game"]["steps"])
        for name in ["memory", "voice", "text", "game-activity"]:
            await self.app.kernel.disable(name)
            self.assertEqual(self.s.director.snapshot()["run"], state["run"])
        self.assertEqual(set(self.s.director.snapshot()["activities"]), {"host"})
        await self.post("message", run=state["run"], target="host", text="保持互动")
        await until(
            lambda: any("留意" in item["text"] for item in self.s.director.snapshot()["lines"])
        )
        await self.post("stop", run=state["run"])

    async def test_retract_keeps_manual_audio_and_queued_lines(self):
        with self.s.screens.attach(False, self.s.public, lambda: None):
            self.s.audio.start("manual", b"audio", "audio/wav", "neutral")
            manual = self.s.audio.clip.id
            state = await self.post("start", speak=True)
            await until(lambda: self.s.broadcast.pending)
            keep = self.s.broadcast.enqueue("manual queue", "neutral")
            await self.post("stop", run=state["run"])
            self.assertEqual(self.s.audio.clip.id, manual)
            self.assertEqual([line.id for line in self.s.broadcast.pending], [keep])
            self.s.broadcast.stop()

    async def test_unload_during_model_request_cannot_publish_stale_answer(self):
        await self.s.settings.update(
            "text", {"provider": "custom", "url": "http://127.0.0.1:9911/v1", "model": "fixture"}
        )
        started = asyncio.Event()

        async def decide(req):
            started.set()
            try:
                await asyncio.Future()
            except asyncio.CancelledError:
                return Reply('{"say":"late"}')

        self.s.model.complete = decide
        with self.s.screens.attach(False, self.s.public, lambda: None) as player:
            await self.post("start", mode="model")
            await asyncio.wait_for(started.wait(), 2)
            await asyncio.wait_for(self.app.kernel.disable("text"), 3)
            self.assertIsNone(self.s.director.snapshot()["run"])
            while not player.queue.empty():
                self.assertNotIn("late", str(player.queue.get_nowait()))

    async def test_director_manual_hold_overrides_model(self):
        await self.s.settings.update(
            "text", {"provider": "custom", "url": "http://127.0.0.1:9911/v1", "model": "fixture"}
        )

        async def model(req):
            if req.tools:
                return Reply('{"next":"wait"}')
            return Reply('{"activity":"resume","say":"hello"}')

        self.s.model.complete = model
        state = await self.post("start", mode="model", game=True, game_tools=["system.time"])
        await until(lambda: self.s.director.snapshot()["lines"])
        await self.post("control", run=state["run"], target="game", action="pause")
        await self.post("message", run=state["run"], target="host", text="go")
        await until(lambda: len(self.s.director.snapshot()["lines"]) == 2)
        self.assertEqual(self.s.director.snapshot()["activities"]["game"]["state"], "paused")

    async def test_expired_or_wrong_scene_cannot_reach_new_session(self):
        from feina.contracts.cognition import Perception, Signal

        ingest = self.app.kernel.require(Perception)
        first = await self.post("start")
        await self.post("stop", run=first["run"])
        again = await self.post("start")
        await until(lambda: self.s.director.snapshot()["lines"])
        for run in (first, again):
            delivered = await ingest.publish(
                Signal("chat", "chat", "Fly：hello", scope=run["run"], id="1")
            )
            self.assertEqual(delivered, int(run == again))
        await until(lambda: len(self.s.director.snapshot()["lines"]) == 2)
        self.assertNotIn("scene", self.s.public(False))

    async def test_game_state_signal_stays_private(self):
        from feina.contracts.cognition import Perception, Signal

        state = await self.post("start", game=True, game_seconds=60)
        await until(lambda: self.s.director.snapshot()["activities"]["game"]["steps"] == 1)
        signal = Signal("game-state", "update", "hidden hand", scope=state["run"])
        delivered = await self.app.kernel.require(Perception).publish(signal)
        self.assertEqual(delivered, 1)
        await until(lambda: self.s.director.snapshot()["activities"]["game"]["steps"] == 2)
        self.assertNotIn("hidden hand", str(self.s.director.snapshot()["lines"]))

    async def test_reconfigure_while_thinking_discards_old_tool_decision(self):
        initial = {"provider": "custom", "url": "http://127.0.0.1:9911/v1", "model": "fixture"}
        await self.s.settings.update("text", initial)
        tool = AsyncMock(return_value="ok")
        self.s.tools.replace("mcp.local", [Tool("play", "play", {"type": "object"}, tool)])
        entered = asyncio.Event()
        release = asyncio.Event()

        async def model(req):
            entered.set()
            await release.wait()
            return Reply("", (Proposal("x", "mcp.local.play", {}),))

        self.s.model.complete = model
        await self.post("start", mode="model", host_tools=["mcp.local.play"])
        await asyncio.wait_for(entered.wait(), 2)
        await self.s.settings.update("text", {**initial, "model": "different"})
        release.set()
        await until(lambda: self.s.director.snapshot()["activities"]["host"]["state"] == "failed")
        tool.assert_not_awaited()
