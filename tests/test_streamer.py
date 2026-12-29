"""Exercises the published streamer contracts against real scheduling and local fixtures."""

import asyncio
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from time import monotonic, time
from unittest.mock import AsyncMock, patch

import httpx

from feina.contracts.activity import Next, State
from feina.contracts.brain import ActivityFactories, Provider
from feina.hosting.build import assemble
from feina.live import Message, Room
from feina.studio.streamer.reasoning import Superseded, TurnScope
from feina.text import Proposal, Reply
from feina.tools import Tool
from tests.test_activities import until
from tests.test_show import PORTS, ROOT


class Pending:
    def __init__(self, env):
        self.env = env

    async def step(self, mail):
        return Next.wait()

    async def close(self):
        pass


class Streamer(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.data = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.app = await self.enterAsyncContext(assemble(ROOT, self.data, PORTS))
        self.s = self.app.studio
        self.d = self.s.director
        self.factories = self.app.kernel.require(ActivityFactories)
        self.client = await self.enterAsyncContext(
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=self.app.endpoint("control")),
                base_url="http://127.0.0.1:9280",
            )
        )

    async def start(self, **options):
        self.state = await self.d.start(
            {"preset": "streamer", "game": True, "game_seconds": 120, "turns": 300, **options}
        )
        self.t = self.d.run.team
        self.run = self.d.run.id
        await asyncio.sleep(0.03)
        return self.t

    async def configure(self, model):
        await self.s.settings.update(
            "text", dict(provider="custom", url="http://127.0.0.1:9911/v1", model="fixture")
        )
        self.s.model.complete = model

    async def command(self, op, **data):
        return await self.client.post(
            "/api/activities/team", json=dict(op=op, run=self.run, **data)
        )

    async def test_c01_atomic_activation_and_unload(self):
        def bad(env):
            raise ValueError("factory error")

        cancel = self.factories.register(Provider("bad", "focus", bad))
        with self.assertRaises(ValueError):
            await self.start(focus_provider="bad")
        self.assertIsNone(self.d.run)
        self.assertFalse(self.d.activities.slots)
        await cancel()
        t = await self.start()
        await self.app.kernel.disable("streamer-social")
        self.assertIsNone(self.d.run)
        self.assertFalse(t.run.removers)
        self.assertTrue(t.pump.done())

    async def test_c02_discovery_and_new_address(self):
        t = await self.start()
        initial = t.bus.resolve("world.inspect")
        await t.add("second", Provider("other", "focus", Pending, ("world.inspect",)))
        with self.assertRaises(ValueError):
            t.bus.resolve("world.inspect")
        self.assertEqual(t.bus.resolve("world.inspect", "focus"), initial)
        await self.d.control(self.run, "focus", "stop")
        await self.d.control(self.run, "focus", "start")
        self.assertNotEqual(initial, t.run.key("focus"))

    async def test_c03_duplicate_request_receipt_and_redelivery(self):
        t = await self.start()
        one = t.tasks.create("social", "test", request_key="key")
        again = t.tasks.create("social", "test", request_key="key")
        self.assertEqual(one["id"], again["id"])
        with self.assertRaises(ValueError):
            t.tasks.create("social", "changed", request_key="key")
        mid = t.bus.send("mind", "social", "topic", {"text": "a"}, key="once")
        address = t.run.key("social")
        self.assertEqual(t.bus.pull(address)[0].id, mid)
        t.bus.release(address)
        self.assertEqual(t.bus.pull(address)[0].id, mid)
        t.bus.finish(mid)
        t.bus.send("mind", "social", "topic", {}, key="once")
        self.assertEqual(t.bus.pull(address), [])
        await until(lambda: not t.tasks.active)
        self.assertEqual(len(t.tasks.summary()), 1)

    async def test_c04_goal_compare_and_activate(self):
        t = await self.start()
        before = t.goals.revision
        p = t.goals.propose("social", "new", expected=before)
        self.assertIsNone(t.goals.propose("social", "second", expected=before))
        self.assertFalse(t.goals.activate(p["id"]))
        await until(lambda: t.goals.revision > before)
        self.assertEqual(t.goals.current["text"], "new")
        with self.assertRaises(ValueError):
            t.goals.propose("social", "old", expected=before)
        self.assertFalse(t.goals.activate(p["id"]))

    async def test_c05_readonly_inquiry_and_worker_scope(self):
        self.factories.register(Provider("hold", "task", Pending))
        t = await self.start(task_provider="hold")
        reply = t.instances["social"].env.ask("focus")
        reply["snapshot"]["energy"] = 100
        self.assertEqual(t.world["energy"], 6)
        self.assertEqual(self.d.snapshot()["activities"]["focus"]["steps"], 1)
        j = t.tasks.create("social", "investigate")
        slot = "task-" + j["id"]
        await until(lambda: t.has(slot))
        env = t.instances[slot].env
        with self.assertRaises(PermissionError):
            env.ask("mind")
        with self.assertRaises(ValueError):
            env.delegate("child")
        with self.assertRaises(PermissionError):
            await TurnScope(env).invoke("system.time", {})
        await self.factories.register(Provider("unused", "task", Pending))()

    async def test_c06_old_answer_cancel_and_replacement(self):
        self.factories.register(Provider("hold", "task", Pending))
        t = await self.start(task_provider="hold")
        j = t.tasks.create("social", "example")
        w = t.tasks.update(j, status="waiting_input", question="which?", question_id="new")
        self.assertEqual(
            (
                await self.command(
                    "answer", id=j["id"], revision=w["revision"], question_id="old", text="x"
                )
            ).status_code,
            422,
        )
        q = t.tasks.change(w["id"], w["revision"], "answer", "x", "new")
        self.assertEqual(q["status"], "queued")
        await until(lambda: t.has("task-" + j["id"]))
        old = t.instances["task-" + j["id"]].env
        r = t.tasks.active[j["id"]]
        t.tasks.change(r["id"], r["revision"], "cancel")
        with self.assertRaises(Superseded):
            old.complete("succeeded", "late")
        self.assertEqual(t.tasks.read(j["id"])["status"], "cancelled")
        await until(lambda: not t.has("task-" + j["id"]))

    async def test_c07_loop_and_scheduled_wakes(self):
        t = await self.start()
        t.bus.wait_for("a", "b")
        with self.assertRaises(ValueError):
            t.bus.wait_for("b", "a")
        mid = t.instances["mind"].env.wake("later", 20)
        self.assertEqual(t.bus.pull(t.run.key("mind")), [])
        t.bus.retries[mid] = time() - 1
        t.bus.deliver()
        await until(lambda: mid not in t.bus.retries)

    async def test_c08_serial_priority_and_no_idle_model_spend(self):
        t = await self.start(model_parallel=1)
        order = []

        async def work(kind):
            async with t.capacity.acquire(kind):
                order.append(kind)

        async with t.capacity.acquire("focus"):
            doing = [asyncio.create_task(work(k)) for k in ("task", "mind", "social")]
            await asyncio.sleep(0.01)
        await asyncio.gather(*doing)
        self.assertEqual(order, ["social", "mind", "task"])

    async def test_c09_unknown_outcome_persists_until_confirmed(self):
        t = await self.start()
        t.db.claim("game", self.run)
        await self.d.stop()
        await self.app.kernel.disable("streamer")
        self.assertEqual(self.d.snapshot()["blocked"], ["game"])
        await self.app.kernel.enable("streamer")
        self.assertEqual(self.d.snapshot()["blocked"], ["game"])
        self.assertFalse(self.d.confirm("game")["blocked"])
        self.assertIsNone(self.d.run)

    async def test_c10_invalidated_prefetch_does_not_affect_manual_audio(self):
        prepared = asyncio.Event()

        async def speak(text):
            await prepared.wait()
            return b"data", "audio/wav"

        with self.s.screens.attach(False, self.s.public, lambda: None):
            self.s.broadcast.bind = lambda: speak
            self.s.broadcast.prefetch = lambda: True
            manual = self.s.audio.start("manual", b"audio", "audio/wav", "neutral")
            t = await self.start(speak=True)
            prepared.set()
            await until(lambda: self.s.broadcast.ready)
            t.goals.current["revision"] += 1
            self.s.audio.report(manual, 1, "ended", 1, 0)
            self.assertIsNone(self.s.audio.clip)
            self.assertFalse(t.memory.heard)
            self.assertEqual(t.voice.recent[0]["phase"], "withdrawn")

    async def test_c11_player_epoch_real_end_and_partial(self):
        with self.s.screens.attach(False, self.s.public, lambda: None):
            t = await self.start()
            key = t.voice.candidate
            epoch = self.s.screens.epoch
            t.voice.shown(key, epoch - 1)
            self.assertFalse(t.memory.heard)
        with self.s.screens.attach(False, self.s.public, lambda: None):
            t.voice.shown(key, epoch)
            self.assertFalse(t.memory.heard)
            self.s.broadcast.bind = lambda: AsyncMock(return_value=(b"audio", "audio/wav"))
            t.options.speak = True
            t.voice.offer("part", "happy")
            await until(lambda: self.s.audio.clip)
            self.s.audio.report(self.s.audio.clip.id, 1, "playing", 0.1, 0)
            self.s.audio.stop()
            self.assertEqual(t.voice.recent[0]["phase"], "partial")
            self.assertFalse(t.memory.heard)
            t.voice.offer("whole", "neutral")
            await until(lambda: self.s.audio.clip)
            self.s.audio.report(self.s.audio.clip.id, 1, "playing", 0.1, 0)
            self.s.audio.report(self.s.audio.clip.id, 2, "ended", 1, 0)
            self.assertEqual(list(t.memory.heard), ["whole"])

    async def test_c12_optional_plugins_and_evidence_for_promise(self):
        for name in ("streamer-relations", "streamer-task", "streamer-episodes", "memory"):
            await self.app.kernel.disable(name)
        with self.s.screens.attach(False, self.s.public, lambda: None):
            t = await self.start(game=False)
            self.d.message(self.run, "social", "答应下局")
            await until(lambda: t.voice.recent[0]["promise"])
            self.assertFalse(t.goals.outstanding())
            t.voice.shown(t.voice.candidate, self.s.screens.epoch)
            self.assertEqual(t.goals.outstanding()[0]["status"], "public")
            await self.d.stop()
            again = await self.start(game=False)
            self.assertTrue(again.goals.outstanding())

    async def test_c13_subject_scope_and_delete(self):
        room = await self.s.switch(Room())
        t = await self.start(audience_memory=True)

        def emit(name, raw, text, eid):
            self.s.inject(room["id"], Message(user=name, subject_id=raw, text=text, event_id=eid))
            return t.memory.contact(room["id"] + ":" + eid)

        self.assertEqual(emit("同名", "12345678", "请叫我小鱼", "a"), "小鱼")
        self.assertEqual(emit("同名", "22", "hi", "b"), "")
        self.assertEqual(emit("同名", "", "hi", "c"), "")
        self.assertNotIn("12345678", str(self.s.public(True)))
        self.assertNotIn("subject_id", str(self.s.public(True)))
        await self.d.stop()
        t = await self.start(audience_memory=True)
        self.assertEqual(emit("改名", "12345678", "hi", "d"), "小鱼")
        m = t.db.recall(t.memory.owner)[0]
        self.assertEqual((await self.command("forget", id=m["id"])).status_code, 200)
        self.assertEqual(emit("改名", "12345678", "hi", "e"), "")
        self.assertFalse(t.db.recall(t.memory.owner))

    async def test_c14_switch_rejects_late_actions(self):
        t = await self.start()
        old = t.instances["social"].env
        old_id = self.run
        await self.d.stop()
        fresh = await self.start()
        with self.assertRaises(Superseded):
            old.delegate("late")
        with self.assertRaises(ValueError):
            self.d.message(old_id, "mind", "late")
        t.voice.offer("late", "neutral")
        self.assertNotIn("late", str(fresh.snapshot()))
        self.assertIsNone(t.bus.send("service", "social", "result", {}))

    async def test_c15_batch_of_writes_denied(self):
        writes = []

        async def fly(args):
            writes.append(args)

        self.s.tools.replace("game", [Tool("fly", "move", {"type": "object"}, fly)])

        async def model(req):
            if req.model_id == "f":
                if not req.batches:
                    return Reply("", (Proposal("a", "system.time", {}),))
                return Reply("", (Proposal("b", "game.fly", {}), Proposal("c", "game.fly", {})))
            return Reply("{}")

        await self.configure(model)
        await self.start(
            mode="model",
            game_model="f",
            game_tools=["system.time", "game.fly"],
            read_tools=["system.time"],
        )
        await until(lambda: self.d.snapshot()["activities"]["focus"]["state"] == State.FAILED)
        self.assertEqual(writes, [])

    async def test_c16_manual_hold_and_plugin_removal(self):
        t = await self.start()
        await self.d.control(self.run, "focus", "pause")
        self.d.message(self.run, "social", "补给站")
        await until(lambda: any(m["event"] == "decision" for m in t.bus.traces))
        self.assertEqual(t.goals.revision, 1)
        self.assertFalse(t.active("focus"))
        await self.d.control(self.run, "focus", "resume")
        self.assertTrue(t.active("focus"))
        await self.app.kernel.disable("streamer-focus")
        self.assertIsNone(self.d.run)

    async def test_stale_real_route_recomputed_once(self):
        t = await self.start()
        t.tasks.create("social", "算路线", kind="route.compare")
        game = t.instances["focus"].program.game
        t.observe_world(dict(game.fly("月湾", 0), map="stars"))
        await until(lambda: any("剩 1 格" in x["text"] for x in t.run.lines))
        self.assertFalse(any("剩 2 格" in x["text"] for x in t.run.lines))
        self.assertEqual(len(t.tasks.summary()), 2)

    async def test_real_harness_four_roles_and_the_actual_mcp_server(self):
        from scripts.star_map import game_server
        from tests.mcp_fixture import serve_mcp

        seen = set()

        async def model(req):
            seen.add(req.model_id)
            if req.model_id == "f":
                count = len(req.batches)
                if count in (0, 2):
                    return Reply("", (Proposal("scan" + str(count), "mcp.stars.scan", {}),))
                if count == 1:
                    view = json.loads(req.batches[0].results[0].result)["structuredContent"]
                    target = next((v for v in ("月湾", "碎星带") if v in view["missing"]), "港口")
                    return Reply(
                        "",
                        (
                            Proposal(
                                "move",
                                "mcp.stars.fly",
                                dict(destination=target, revision=view["revision"]),
                            ),
                        ),
                    )
                final = json.loads(req.batches[-1].results[0].result)["structuredContent"]
                return Reply(
                    json.dumps(
                        dict(
                            report="完成动作",
                            next="finish" if final["status"] == "won" else "continue",
                            delivery="proactive",
                        )
                    )
                )
            if req.model_id == "s":
                return Reply(
                    '{"say":"出发","research":"查时间"}'
                    if not self.t_or_none() or "task" not in self.t.capacity.used
                    else '{"say":"收到"}'
                )
            if req.model_id == "worker":
                if not req.batches:
                    return Reply("", (Proposal("read", "system.time", {}),))
                return Reply('{"status":"succeeded","result":"已核对时间"}')
            return Reply('{"decision":"continue"}')

        await self.configure(model)
        async with serve_mcp(game_server()) as url:
            await self.s.mcp.replace({"stars": url})
            try:
                await until(lambda: "mcp.stars.scan" in self.s.tools.readonly())
                t = await self.start(
                    mode="model",
                    mind_model="m",
                    host_model="s",
                    game_model="f",
                    task_model="worker",
                    game_seconds=1,
                    read_tools=["mcp.stars.scan"],
                    game_tools=["mcp.stars.scan", "mcp.stars.fly"],
                    task_tools=["system.time"],
                )
                async with asyncio.timeout(9):
                    while t.goals.current["status"] != "done":
                        await asyncio.sleep(0.05)
                self.assertEqual(seen, {"m", "s", "f", "worker"})
                self.assertEqual(t.world["revision"], 3)
                self.assertTrue(any(j["status"] == "succeeded" for j in t.tasks.summary()))
            finally:
                await self.d.stop()
                await self.s.mcp.replace({})

    def t_or_none(self):
        return getattr(self, "t", None)

    async def test_external_provider_restricted_ports_and_revocation(self):
        installed = self.factories.register(Provider("guest", "social", Pending))
        t = await self.start(social_provider="guest")
        port = t.instances["social"].program.env
        self.assertFalse(hasattr(port, "team"))
        self.assertIsNone(port.approve)
        self.assertIsNone(port.complete)
        focus = port.discover("world.inspect")[0]["address"]
        self.assertTrue(port.send(focus, "hint", "留意前方"))
        with self.assertRaises(PermissionError):
            port.send(focus, "retry", "不能绕过 Mind")
        with self.assertRaises(PermissionError):
            t.bus.send("social", "mind", "outcome", {})
        with self.assertRaises(PermissionError):
            await port.decide("", None, {})
        await self.d.control(self.run, "focus", "stop")
        await self.d.control(self.run, "focus", "start")
        with self.assertRaises(ValueError):
            port.send(focus, "hint", "旧地址")
        await installed()
        self.assertIsNone(self.d.run)
        with self.assertRaises(Superseded):
            port.speak("不应播出")
        self.factories.register(Provider("guest", "social", Pending))
        other = await self.start(social_provider="guest")
        self.assertNotEqual(other.run.key("social"), port.address)

    async def test_inquiry_is_a_frozen_copy_without_control(self):
        t = await self.start()
        t.bus.remember("focus", "抵达月湾", 1)
        start = self.d.snapshot()["activities"]["focus"]["steps"]
        job = t.tasks.create("social", "发生了什么", kind="inquiry")
        t.bus.remember("focus", "抵达碎星带", 2)
        await until(lambda: not t.tasks.active)
        result = t.tasks.read(job["id"])
        self.assertEqual(result["result"], "抵达月湾")
        self.assertEqual(result["evidence"], ["focus.summary"])
        self.assertEqual(self.d.snapshot()["activities"]["focus"]["steps"], start)
        self.assertFalse(t.tasks.snapshots)
        with self.assertRaises(ValueError):
            t.tasks.create("focus", "自己询问自己", kind="inquiry")

    async def test_pending_worker_expires_and_cannot_complete_without_evidence(self):
        self.factories.register(Provider("hold", "task", Pending))
        t = await self.start(task_provider="hold")
        job = t.tasks.create("social", "等待", deadline=1)
        slot = "task-" + job["id"]
        await until(lambda: t.has(slot))
        port = t.instances[slot].program.env
        self.assertIsNone(port.send)
        self.assertIsNone(port.delegate)
        self.assertIsNone(port.speak)
        port.task["goal"] = "已篡改的副本"
        self.assertEqual(t.tasks.active[job["id"]]["goal"], "等待")
        await until(lambda: job["id"] not in t.tasks.active)
        self.assertEqual(t.tasks.read(job["id"])["status"], "expired")
        with self.assertRaises(Superseded):
            port.complete("succeeded", "迟到", ["fixture"])
        second = t.tasks.create("social", "无来源")
        self.assertEqual(t.tasks.finish(second, "succeeded", "猜测")["status"], "blocked")

    async def test_round_restart_is_new_world_operator_hold_cancels_replay(self):
        t = await self.start(continuous=True)
        world_id = t.world["world_id"]
        for revision in range(3):
            self.d.message(self.run, "focus", "继续")
            await until(lambda revision=revision: t.world["revision"] > revision)
        await until(lambda: t.replay)
        t.replay = (time() - 1, *t.replay[1:])
        await t.replay_if_due()
        await until(lambda: t.world.get("revision") == 0)
        self.assertNotEqual(world_id, t.world["world_id"])
        self.assertEqual(t.round, 2)
        self.assertTrue(t.goals.current["supply"])
        self.assertEqual(len(t.memory.world), 1)
        await self.d.control(self.run, "focus", "pause")
        self.assertFalse(t.schedule_round("不得自动重启"))
        self.assertFalse(t.replay)
        self.assertFalse(t.capacity.used)

    async def test_cross_show_map_reflection_and_paging(self):
        t = await self.start(character_key="feina", world_key="slot1")
        before = t.memory.context("focus")["past_map_hints"]
        self.assertTrue(before)
        t.memory.episode("同一条路线")
        t.memory.episode("同一条路线")
        await self.d.stop()
        again = await self.start(character_key="feina", world_key="slot2")
        self.assertIn("2 次", again.memory.context("mind")["review"])
        self.assertFalse(again.db.recall(again.memory.owner, "map", "world:other"))
        self.assertEqual(len(again.db.recall(again.memory.owner, "map", "world:slot1")), 1)
        await self.app.kernel.disable("streamer-map")
        await self.app.kernel.disable("streamer-reflection")
        self.assertEqual(again.memory.context("focus")["past_map_hints"], [])
        self.assertNotIn("review", again.memory.context("mind"))
        for i in range(22):
            again.memory.episode(str(i))
        view = again.snapshot()
        self.assertTrue(view["more_records"])
        self.assertEqual(len(view["memories"]), 20)
        second = (
            await self.client.get("/api/activities/records", params={"run": self.run, "offset": 20})
        ).json()
        self.assertEqual(len(second["memories"]), 6)
        self.assertNotIn("subject", str(second))
        await self.d.stop()
        fresh = await self.start(character_key="other")
        self.assertFalse(fresh.snapshot()["memories"])

    async def test_receipt_storage_failure_does_not_break_playback(self):
        with self.s.screens.attach(False, self.s.public, lambda: None):
            self.s.broadcast.bind = lambda: AsyncMock(return_value=(b"audio", "audio/wav"))
            t = await self.start(speak=True)
            await until(lambda: self.s.audio.clip)
            line = self.s.audio.clip.id
            self.s.audio.report(line, 1, "playing", 0.1, 0)
            with patch.object(t.db, "put", side_effect=sqlite3.OperationalError()):
                self.s.audio.report(line, 2, "ended", 1, 0)
            self.assertIsNone(self.s.audio.clip)
            self.assertFalse(t.memory.heard)
            self.assertIn("回执", t.run.error)
            self.assertFalse(t.voice.lines)

    async def test_no_write_after_irrelevant_read_and_rejected_arguments_leave_no_lock(self):
        writes = []

        async def scan(args):
            return {"revision": 0, "status": "playing"}

        async def fly(args):
            writes.append(args)
            return {"revision": 1, "status": "won"}

        self.s.tools.replace(
            "game",
            [
                Tool("scan", "observe", {"type": "object"}, scan, True),
                Tool("fly", "move", {"type": "object", "required": ["revision"]}, fly),
            ],
        )
        t = await self.start()
        t.options.game_tools = ["system.time", "game.scan", "game.fly"]
        t.options.read_tools = ["system.time", "game.scan"]
        env = t.instances["focus"].env
        bad = TurnScope(env)
        await bad.invoke("system.time", {})
        self.assertFalse(bad.observed)
        with self.assertRaises(PermissionError):
            await bad.invoke("game.fly", {"revision": 0})
        invalid = TurnScope(env)
        await invalid.invoke("game.scan", {})
        with self.assertRaises(ValueError):
            await invalid.invoke("game.fly", {})
        self.assertFalse(t.db.blocked())
        good = TurnScope(env)
        await good.invoke("game.scan", {})
        await good.invoke("game.fly", {"revision": 0})
        self.assertFalse(good.observed)
        self.assertFalse(t.db.blocked())
        self.assertEqual(writes, [{"revision": 0}])

    async def test_proposal_requires_new_read_only_evidence_in_model_mode(self):
        observations = []

        async def scan(args):
            observations.append(1)
            return {"revision": len(observations), "status": "playing"}

        self.s.tools.replace("world", [Tool("scan", "scan", {"type": "object"}, scan, True)])

        async def model(req):
            if req.model_id == "m":
                return Reply('{"decision":"accept"}')
            if req.model_id == "f" and "目标切换前只读核对" in req.system:
                if not req.batches:
                    return Reply("", (Proposal("a", "world.scan", {}),))
                return Reply('{"ready":false,"reason":"不宜切换"}')
            return Reply("{}")

        await self.configure(model)
        t = await self.start(
            mode="model",
            mind_model="m",
            game_model="f",
            game_tools=["world.scan"],
            read_tools=["world.scan"],
        )
        p = t.goals.propose("social", "改道")
        await until(lambda: t.goals.pending is None)
        self.assertEqual(len(observations), 1)
        self.assertEqual(t.goals.revision, 1)
        self.assertEqual(t.db.get(self.run, "proposal", p["id"])["state"], "stale_or_blocked")

    async def test_two_hours_virtual_activity_timers_no_viewers(self):
        # Accelerate activity deadlines only. SQLite and message delivery stay on real time.
        async def model(req):
            return Reply("{}")

        await self.configure(model)
        clock = monotonic()
        with patch("feina.activity.runtime.monotonic", side_effect=lambda: clock):
            t = await self.start(
                mode="model",
                game_tools=["system.time"],
                read_tools=["system.time"],
                idle_seconds=60,
                review_seconds=60,
            )
            mind = self.d.activities.current(t.run.key("mind"))
            social = self.d.activities.current(t.run.key("social"))
            for minute in range(120):
                if minute in (1, 3, 10):
                    t.observe_world(
                        dict(revision=minute, status="playing" if minute != 3 else "loading")
                    )
                if minute == 30:
                    await self.d.control(self.run, "focus", "pause")
                if minute == 60:
                    await self.d.control(self.run, "focus", "resume")
                if minute == 90:
                    await self.d.control(self.run, "focus", "stop")
                clock += 60
                steps = (mind.steps, social.steps)
                mind.wake.set()
                social.wake.set()
                await until(lambda steps=steps: mind.steps > steps[0] and social.steps > steps[1])
            self.assertEqual(t.goals.revision, 1)
            self.assertEqual(t.capacity.used["social"], 4)
            self.assertLessEqual(t.capacity.used["mind"], 6)
            self.assertEqual(t.capacity.used["focus"], 2)
            self.assertFalse(t.tasks.active)
            self.assertFalse(t.run.lines)

    async def test_high_volume_ingress_is_bounded_and_gifts_survive(self):
        room = await self.s.switch(Room())
        t = await self.start(turns=5000)
        for i in range(500):
            self.s.inject(
                room["id"], Message(kind="gift" if i == 0 else "chat", user=str(i), text="加油")
            )
        self.assertEqual(t.traffic["incoming"], 500)
        self.assertEqual(t.traffic["gifts"], 1)
        self.assertEqual(t.traffic["dropped"], 436)
        await until(lambda: any("礼物" in line["text"] for line in t.run.lines))
        self.assertFalse(t.capacity.used)

    async def test_trace_connects_chat_proposal_task_and_player(self):
        room = await self.s.switch(Room())
        with self.s.screens.attach(False, self.s.public, lambda: None):
            t = await self.start()
            self.s.inject(
                room["id"], Message(user="小船", text="要不要绕到补给站", event_id="same")
            )
            await until(lambda: t.goals.revision > 1 and not t.tasks.active and not t.bus.retries)
            trace = room["id"] + ":same"
            self.assertEqual(t.tasks.summary()[0]["trace"], trace)
            self.assertEqual(t.voice.recent[0]["trace"], trace)
            t.voice.shown(t.voice.candidate, self.s.screens.epoch)
            events = {e["event"] for e in t.bus.traces if e["trace"] == trace}
            self.assertTrue(
                {
                    "accepted",
                    "proposal",
                    "offer",
                    "succeeded",
                    "result",
                    "goal_active",
                    "caption_shown",
                }
                <= events,
                events,
            )

    async def test_dispatched_timeout_persists_but_read_timeout_does_not_lock(self):
        async def scan(args):
            return {"revision": 0, "status": "playing"}

        async def timeout(args):
            raise TimeoutError

        self.s.tools.replace(
            "world",
            [
                Tool("scan", "scan", {"type": "object"}, scan, True),
                Tool("read", "read", {"type": "object"}, timeout, True),
                Tool("move", "move", {"type": "object"}, timeout),
            ],
        )
        t = await self.start()
        t.options.game_tools = ["world.scan", "world.move", "world.read"]
        t.options.read_tools = ["world.scan", "world.read"]
        env = t.instances["focus"].env
        with self.assertRaises(TimeoutError):
            await TurnScope(env).invoke("world.read", {})
        self.assertFalse(self.d.blocked())
        scope = TurnScope(env)
        await scope.invoke("world.scan", {})
        with self.assertRaises(TimeoutError):
            await scope.invoke("world.move", {})
        self.assertEqual(self.d.blocked(), ["game"])
        self.assertEqual(t.db.blocked(), ["game"])
        self.assertFalse(t.writing)
        await self.d.stop()
        self.assertFalse(self.d.confirm("game")["blocked"])

    async def test_long_caption_queues_behind_manual_and_waits_for_last_segment(self):
        with self.s.screens.attach(False, self.s.public, lambda: None):
            clip = self.s.audio.start("manual", b"audio", "audio/wav", "neutral")
            t = await self.start()
            t.voice.offer("长" * 160, "neutral")
            line = t.voice.recent[0]
            self.assertEqual(line["phase"], "caption_waiting")
            t.voice.shown(line["id"], self.s.screens.epoch)
            self.assertFalse(t.memory.heard)
            self.s.audio.report(clip, 1, "ended", 2, 0)
            t.voice.tick()
            self.assertEqual(line["phase"], "caption_pending")
            self.assertGreater(line["until"] - time(), 20)
            t.voice.shown(line["id"], self.s.screens.epoch)
            self.assertEqual(len(t.memory.heard), 1)

    async def test_scheduler_failure_requires_new_show(self):
        t = await self.start()
        with patch.object(t.bus, "deliver", side_effect=sqlite3.OperationalError()):
            await until(lambda: t.pump.done())
        self.assertTrue(t.faulted)
        self.assertFalse(t.active("focus"))
        self.assertFalse(t.voice.lines)
        with self.assertRaises(ValueError):
            await self.d.control(self.run, "focus", "start")
        await self.d.stop()
        again = await self.start()
        self.assertTrue(again.active("focus"))
