import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock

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
