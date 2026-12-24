import asyncio
import tempfile
import unittest
from contextlib import AsyncExitStack
from pathlib import Path

import httpx

from feina.avatar import Appearance, Cue, Performance
from feina.config import Route, Store
from feina.gateway import create
from feina.hosting.build import build
from feina.live import Message, Room, Session
from feina.live.bilibili import normalize
from feina.playout import Playback
from feina.studio.schema import Layout, Profile
from feina.tools import Registry, Tool

ROOT = Path(__file__).resolve().parents[1]


class Modules(unittest.IsolatedAsyncioTestCase):
    async def test_events_and_isolation(self):
        sent = []
        live = Session(lambda k, v: sent.append(k), {})
        sid = (await live.switch(Room()))["id"]
        m = Message(user="小鱼", text="早上好", event_id="1")
        self.assertTrue(live.accept(sid, m))
        self.assertFalse(live.accept(sid, m))
        self.assertEqual(live.counts, {"chat": 1})
        new = (await live.switch(Room(room="2")))["id"]
        self.assertFalse(live.accept(sid, m))
        self.assertFalse(live.history)
        self.assertTrue(live.accept(new, m))
        await live.switch()
        self.assertEqual(sent.count("event"), 2)

    def test_platform_data(self):
        self.assertEqual(
            normalize({"type": "DANMU_MSG", "data": {"info": [None, "hello", [1, "观众"]]}}).text,
            "hello",
        )
        gift = normalize(
            {
                "type": "SEND_GIFT",
                "data": {"data": {"uname": "观众", "giftName": "花", "num": 3, "tid": "1"}},
            }
        )
        self.assertEqual((gift.kind, gift.text), ("gift", "花 × 3"))

    def test_playout_clock_and_stale_frames(self):
        t = 0
        perf = Performance(lambda: t)
        p = Playback(lambda *_: None, lambda *_: None, perf.speak, lambda: t)
        clip = p.start("hello", b"x", "audio/wav", "happy")
        self.assertEqual(perf.level, 0)
        p.report(clip, 1, "playing", 0.3, 0.72)
        self.assertEqual(perf.level, 0.72)
        p.report(clip, 0, "ended", 0.7, 0)
        self.assertEqual(perf.level, 0.72)
        p.report(clip, 2, "paused", 0.4, 0.72)
        self.assertEqual(perf.level, 0)
        t = 30
        p.expire()
        self.assertEqual(p.phase, "paused")
        new = p.start("another", b"y", "audio/wav", "shy")
        p.report(clip, 3, "playing", 1, 0.9)
        self.assertEqual(perf.level, 0)
        p.report(new, 0, "playing", 0, 1)
        t += 1
        p.expire()
        self.assertEqual(perf.level, 0)
        t += 17
        p.expire()
        self.assertIsNone(p.clip)

    def test_performance(self):
        now = 0
        perf = Performance(lambda: now)
        perf.play(Cue(mood="shy", gesture="tilt", duration=1))
        a = Appearance(rest="thinking")
        now = 0.45
        perf.speak(0.6, "happy")
        pose = perf.sample(a)
        self.assertEqual((pose.mood, pose.gesture, pose.mouth), ("shy", "tilt", 0.6))
        now = 1.2
        self.assertEqual(perf.sample(a).mood, "happy")
        perf.speak(0, None)
        self.assertEqual(perf.sample(a).mood, "thinking")

    def test_config_roundtrip(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "config.json"
            schemas = {"profile": Profile, "layout": Layout}
            store = Store(f, schemas)
            store.replace("profile", {"name": "飞娜测试"})
            self.assertEqual(Store(f, schemas)["profile"].name, "飞娜测试")
            self.assertIsNone(store["layout"].items)
            store.replace("layout", {"items": [{"kind": "new_widget", "x": 0, "y": 1}]})
            data = store["layout"].model_dump()
            data["items"] *= 2
            with self.assertRaises(ValueError):
                store.replace("layout", data)
            self.assertEqual(len(Store(f, schemas)["layout"].items), 1)

    def test_caption_follows_progress(self):
        audio = Playback(lambda *_: None, lambda *_: None, lambda *_: None)
        clip = audio.start("甲" * 36 + "乙" * 36, b"x", "audio/wav", "neutral")
        audio.report(clip, 0, "playing", 1, 0.2, 10)
        self.assertEqual(audio.state()["text"], "甲" * 36)
        audio.report(clip, 1, "playing", 6, 0.2, 10)
        self.assertEqual(audio.state()["text"], "乙" * 36)
        audio.report(clip, 2, "ended", 10, 0, 10)
        self.assertEqual(audio.state()["text"], "")

    def test_key_scope(self):
        r = Route(url="https://example.org/test", provider="a")
        self.assertNotEqual(r.account("text"), r.account("voice"))
        self.assertNotEqual(
            r.account("text"), r.model_copy(update={"url": "https://example.com"}).account("text")
        )
        with self.assertRaises(ValueError):
            Route(url="https://example.com?key=test", provider="custom")

    async def test_registry(self):
        reg = Registry()

        async def add(args):
            return args["num"] + 1

        tool = Tool(
            "inc",
            "测试",
            {"type": "object", "properties": {"num": {"type": "integer"}}, "required": ["num"]},
            add,
        )
        reg.replace("test", [tool])
        self.assertEqual(await reg.invoke("test.inc", {"num": 1}), 2)
        with self.assertRaises(ValueError):
            await reg.invoke("test.inc", {"num": "1"})
        reg.remove("test")
        with self.assertRaises(ValueError):
            await reg.invoke("test.inc", {"num": 1})


class Applications(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.stack = AsyncExitStack()
        self.addAsyncCleanup(self.stack.aclose)
        d = Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        self.data = d
        ports = {"control": 9280, "overlay": 9281, "portrait": 9282}
        s = self.s = await self.stack.enter_async_context(build(ROOT, d, ports))
        for key, port in ports.items():
            client = httpx.AsyncClient(
                transport=httpx.ASGITransport(app=create(key, ROOT, s)),
                base_url=f"http://127.0.0.1:{port}",
            )
            setattr(self, key, await self.stack.enter_async_context(client))

    async def test_surface_scope(self):
        for client in (self.overlay, self.portrait):
            self.assertEqual((await client.get("/")).status_code, 200)
            self.assertEqual((await client.get("/api/settings")).status_code, 404)
        self.assertEqual(
            (
                await self.control.get("/api/state", headers={"origin": "http://127.0.0.1:9281"})
            ).status_code,
            403,
        )
        self.assertEqual((await self.control.get("/api/state")).status_code, 200)

    async def test_speech_does_not_need_agent(self):
        await self.control.put("/api/settings/voice", json={"provider": "tone"})
        clip = await self.control.post("/api/preview", json={"text": "test"})
        self.assertTrue(clip.content.startswith(b"RIFF"))
        self.assertIsNone(self.s.audio.clip)
        self.assertEqual(
            (await self.control.post("/api/say", json={"text": "test"})).status_code, 422
        )

    async def test_interrupt_during_synthesis(self):
        gate = asyncio.Event()

        class Pending:
            def bind(self):
                return self.synthesize

            async def synthesize(self, text):
                await gate.wait()
                return b"data", "audio/wav"

        s = self.s
        s.speech.bind = Pending().bind
        with s.screens.attach(False, s.public, s.release):
            task = asyncio.create_task(s.speak("test", "neutral"))
            await asyncio.sleep(0)
            s.command("stop", 0)
            gate.set()
            with self.assertRaises(ValueError):
                await task
            self.assertIsNone(s.audio.clip)

    async def test_room_switch_stops_output(self):
        s = self.s
        r = (await self.control.post("/api/room", json={})).json()
        s.audio.start("x", b"x", "audio/wav", "happy")
        await self.control.post("/api/room", json={"room": "new"})
        self.assertIsNone(s.audio.clip)
        res = await self.control.post(
            "/api/room/" + r["id"] + "/events", json={"user": "A", "text": "test"}
        )
        self.assertEqual(res.status_code, 422)

    async def test_explicit_relay(self):
        r = (
            await self.control.post("/api/room", json={"platform": "douyin", "room": "456"})
        ).json()
        url = "/api/room/" + r["id"] + "/events"
        event = dict(user="A", kind="gift", text="星星", event_id="hello")
        self.assertTrue((await self.control.post(url, json=event)).json()["accepted"])
        self.assertFalse((await self.control.post(url, json=event)).json()["accepted"])

    async def test_settings_keep_credentials_out_of_json(self):
        from unittest.mock import Mock

        credentials = Mock()
        credentials.read.return_value = ""
        self.s.settings.vault.read = credentials.read
        self.s.settings.vault.write = credentials.write
        body = {
            "provider": "openai",
            "url": "https://example.org/v1",
            "model": "demo",
            "secret": "test-key-only",
        }
        result = await self.control.put("/api/settings/text", json=body)
        self.assertEqual(result.status_code, 200)
        self.assertNotIn("test-key-only", result.text)
        credentials.write.assert_called_once()
        self.assertNotIn("test-key-only", (self.data / "settings.json").read_text(encoding="utf8"))
        body.pop("secret")
        body["url"] = "https://example.net/v1"
        self.assertEqual((await self.control.put("/api/settings/text", json=body)).status_code, 422)

    async def test_stale_layout_cannot_overwrite_newer_publish(self):
        path = "/api/settings/layout"
        before = self.s.settings.store["layout"].model_dump()
        newer = {"theme": "ocean", "items": []}
        result = await self.control.patch(path, json={"expected": before, "value": newer})
        self.assertEqual(result.status_code, 200)
        failed = await self.control.patch(path, json={"expected": before, "value": before})
        self.assertEqual(failed.status_code, 409)
        self.assertEqual(failed.json()["current"], newer)
        self.assertEqual(self.s.public(False)["layout"], newer)
        refused = await self.control.patch("/api/settings/text", json={"expected": {}, "value": {}})
        self.assertEqual(refused.status_code, 422)

    async def test_empty_and_external_layout(self):
        for items in ([], [{"kind": "external_widget", "x": 0, "y": 0.5}]):
            response = await self.control.put("/api/settings/layout", json={"items": items})
            self.assertEqual(response.status_code, 200)
            self.assertEqual(len(self.s.public(False)["layout"]["items"]), len(items))

    async def test_waiting_lines_are_private_and_scoped_to_room_and_player(self):
        s = self.s
        self.assertEqual(
            (await self.control.post("/api/queue", json={"text": "offline"})).status_code, 422
        )
        with s.screens.attach(False, s.public, s.release) as player:
            with s.screens.attach(True, s.public, s.release) as desk:
                for _ in range(2):
                    s.audio.start("active", b"x", "audio/wav", "neutral")
                    queued = await self.control.post("/api/queue", json={"text": "waiting"})
                    self.assertEqual(queued.status_code, 202)
                    self.assertNotIn("waiting", str(s.public(False)))
                    packets = []
                    while not player.queue.empty():
                        packets.append(player.queue.get_nowait())
                    self.assertNotIn("waiting", str(packets))
                    messages = []
                    while not desk.queue.empty():
                        messages.append(desk.queue.get_nowait())
                    self.assertIn("waiting", str(messages))
                    if _ == 0:
                        await s.switch(Room(room="new"))
                        self.assertFalse(s.broadcast.pending)
                        self.assertIsNone(s.audio.clip)
        self.assertFalse(s.broadcast.pending)
        self.assertIsNone(s.audio.clip)

    async def test_rehearsal_is_stateless_and_does_not_run_tools(self):
        from unittest.mock import AsyncMock

        from feina.text import Proposal, Reply

        model = AsyncMock()
        model.complete.return_value = Reply("", (Proposal("a", "system.time", {}),))
        self.s.model.complete = model.complete
        self.s.tools.invoke = AsyncMock()
        body = {
            "text": "时间",
            "history": [{"role": "user", "text": "之前"}],
            "tools": ["system.time"],
        }
        response = await self.control.post("/api/generate", json=body)
        self.assertEqual(response.json()["calls"][0]["name"], "system.time")
        self.assertEqual(len(model.complete.call_args.args[0].messages), 2)
        self.s.tools.invoke.assert_not_awaited()
        body["tools"] = ["offline.tool"]
        self.assertEqual((await self.control.post("/api/generate", json=body)).status_code, 422)
        model.complete.return_value = Reply("新的一轮")
        response = await self.control.post("/api/generate", json={"text": "你好"})
        self.assertEqual(response.json(), {"text": "新的一轮"})
        self.assertEqual(len(model.complete.call_args.args[0].messages), 1)
