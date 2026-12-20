import asyncio
import base64
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

import httpx
from PIL import Image

from feina import text, voice
from feina.config.catalog import Catalog
from feina.hosting.diagnostics import diagnostics
from feina.live.bilibili import normalize
from feina.playout import Buffer, Playback
from feina.studio.broadcast import Broadcast
from feina.studio.schema import Layout, Scenes
from feina.tools import Registry, Rules, Tool
from feina.voice.audio import describe
from feina.voice.streaming import Chunk


class AdvancedModel(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        image = io.BytesIO()
        Image.new("RGB", (5, 5), "blue").save(image, format="PNG")
        self.image = text.Picture(
            mime="image/png", data=base64.b64encode(image.getvalue()).decode()
        )
        self.request = text.Request(
            (text.Message(role="user", text="read"),),
            tools=(text.Function("a.b", "example", {"type": "object"}),),
            picture=self.image,
            output_schema={
                "type": "object",
                "required": ["answer"],
                "properties": {"answer": {"type": "integer"}},
                "additionalProperties": False,
            },
            results=(
                text.ToolResult(
                    name="a.b", id="c1", arguments={}, result="123", signature="opaque"
                ),
            ),
        )

    async def model(self, name, handler, disable=None):
        client = await self.enterAsyncContext(
            httpx.AsyncClient(transport=httpx.MockTransport(handler))
        )
        catalog = Catalog("text", text.PRESETS, text.PROTOCOLS, Mock(read=lambda _: "test"))
        opt = text.PRESETS[name]
        return text.Generation(
            client,
            lambda: text.TextRoute(
                provider=name, url=opt.url, model=opt.model, disabled_features=disable or []
            ),
            catalog,
        )

    async def test_multimodal_schema_and_explicit_tool_results(self):
        for provider in ("openai", "claude", "gemini"):

            def answer(req, provider=provider):
                body = json.loads(req.content)
                self.assertIn(self.image.data, req.content.decode())
                self.assertIn("123", req.content.decode())
                payload = '{"answer":123}'
                if provider == "openai":
                    self.assertEqual(
                        body["response_format"]["json_schema"]["schema"], self.request.output_schema
                    )
                    self.assertEqual(body["messages"][-1]["tool_call_id"], "c1")
                    self.assertEqual(body["messages"][0]["content"][-1]["type"], "image_url")
                    return httpx.Response(
                        200, json={"choices": [{"message": {"content": payload}}]}
                    )
                if provider == "claude":
                    self.assertEqual(
                        body["output_config"]["format"]["schema"], self.request.output_schema
                    )
                    self.assertEqual(body["messages"][-1]["content"][0]["tool_use_id"], "c1")
                    self.assertEqual(
                        body["messages"][0]["content"][0]["source"]["media_type"], "image/png"
                    )
                    return httpx.Response(200, json={"content": [dict(type="text", text=payload)]})
                self.assertEqual(
                    body["generationConfig"]["responseJsonSchema"], self.request.output_schema
                )
                self.assertEqual(body["contents"][-2]["parts"][0]["thoughtSignature"], "opaque")
                self.assertEqual(body["contents"][-1]["parts"][0]["functionResponse"]["id"], "c1")
                return httpx.Response(
                    200, json={"candidates": [{"content": {"parts": [{"text": payload}]}}]}
                )

            result = await (await self.model(provider, answer)).complete(self.request)
            self.assertEqual(result.structured, {"answer": 123})

    async def test_stream_binds_route_before_iteration(self):
        def respond(req):
            self.assertEqual(req.url.host, "api.openai.com")
            return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})

        service = await self.model("openai", respond)
        events = service.stream(text.Request((text.Message(role="user", text="hello"),)))
        service.route = lambda: text.TextRoute(provider="disabled")
        replies = [item async for item in events]
        self.assertEqual(replies[-1].text, "ok")

    async def test_permissions_and_invalid_output(self):
        for feature in ("vision", "tools", "structured"):
            service = await self.model(
                "openai", lambda _: self.fail("disabled request sent"), [feature]
            )
            with self.assertRaises(ValueError):
                await service.complete(self.request)
        service = await self.model(
            "openai",
            lambda _: httpx.Response(
                200, json={"choices": [{"message": {"content": '{"answer":"wrong"}'}}]}
            ),
        )
        with self.assertRaisesRegex(ValueError, "校验"):
            await service.complete(self.request)
        with self.assertRaises(ValueError):
            text.Picture(mime="image/jpeg", data=self.image.data)
        with self.assertRaises(ValueError):
            text.Request(
                self.request.messages,
                output_schema={"type": "object", "$ref": "https://example.org"},
            )


class Policy(unittest.IsolatedAsyncioTestCase):
    async def test_concurrency_cancel_disabled_and_manual(self):
        rules = Rules(limit=1)
        registry = Registry(lambda: rules)
        gate = asyncio.Event()

        async def wait(args):
            await gate.wait()
            return "private-output"

        registry.replace("ui", [Tool(key, "", {"type": "object"}, wait) for key in ("a", "b")])
        task = asyncio.create_task(registry.invoke("ui.a", {"private-input": True}))
        await asyncio.sleep(0)
        for key in ("ui.a", "ui.b"):
            with self.assertRaisesRegex(ValueError, "繁忙"):
                await registry.invoke(key, {})
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertFalse(registry.status()["active"])
        rules = Rules(overrides={"ui.a": {"access": "manual"}, "ui.b": {"access": "disabled"}})
        self.assertFalse(registry.describe())
        gate.set()
        with self.assertRaises(ValueError):
            await registry.invoke("ui.a", {})
        with self.assertRaises(ValueError):
            await registry.invoke("ui.b", {}, manual=True)
        self.assertEqual(await registry.invoke("ui.a", {}, manual=True), "private-output")
        self.assertNotIn("private", str(registry.status()))
        self.assertEqual(registry.status()["recent"][0]["status"], "ok")

    async def test_timeout_releases_slot(self):
        registry = Registry(lambda: Rules(overrides={"a.b": {"seconds": 0.1}}))
        registry.replace("a", [Tool("b", "", {}, lambda _: asyncio.sleep(1))])
        with self.assertRaises(TimeoutError):
            await registry.invoke("a.b", {})
        self.assertFalse(registry.status()["active"])
        self.assertEqual(registry.status()["recent"][0]["status"], "timeout")


class Streaming(unittest.IsolatedAsyncioTestCase):
    async def test_eleven_timing_and_doubao_stream(self):
        audio = base64.b64encode(b"ID3" + b"0" * 128).decode()

        def serve(req):
            if "elevenlabs" in req.url.host:
                self.assertTrue(req.url.path.endswith("/stream/with-timestamps"))
                packet = {
                    "audio_base64": audio,
                    "alignment": {
                        "characters": ["A", "B"],
                        "character_start_times_seconds": [0, 0.1],
                        "character_end_times_seconds": [0.1, 0.2],
                    },
                }
                return httpx.Response(200, text=(json.dumps(packet) + "\n") * 2)
            return httpx.Response(
                200,
                text="data: "
                + json.dumps({"code": 0, "data": audio})
                + '\n\ndata: {"code":20000000}\n\n',
            )

        async with httpx.AsyncClient(transport=httpx.MockTransport(serve)) as client:
            for provider in ("eleven", "doubao"):
                catalog = Catalog(
                    "voice", voice.PRESETS, voice.PROTOCOLS, Mock(read=lambda _: "test")
                )
                opt = voice.PRESETS[provider]
                route = voice.VoiceRoute(
                    provider=provider, model=opt.model, url=opt.url, voice=opt.voice, streaming=True
                )
                speech = voice.Speech(client, lambda route=route: route, catalog)
                chunks = [c async for c in await speech.bind()("ABAB")]
                self.assertEqual(chunks[0].data, base64.b64decode(audio))
                if provider == "eleven":
                    self.assertAlmostEqual(chunks[-1].marks[-1][0], 0.3)
        self.assertEqual(describe(voice.local.tone()).sample_rate, 24000)
        with self.assertRaises(ValueError):
            voice.VoiceRoute(provider="tone", streaming=True)

    async def test_prefetch_is_bounded_and_respects_pause(self):
        calls = []

        async def synth(value):
            calls.append(value)
            return b"data", "audio/wav"

        player = Playback(lambda *_: None, lambda *_: None, lambda *_: None)
        queue = Broadcast(player, lambda: synth, lambda: True, lambda *_: None, lambda: True)
        self.addAsyncCleanup(queue.close)
        a = await queue.speak("one", "happy")
        b = queue.enqueue("two", "neutral")
        c = queue.enqueue("three", "neutral")
        await queue.task
        self.assertEqual(calls, ["one", "two"])
        self.assertEqual(queue.state()["ready"], b)
        player.report(a, 0, "paused", 0, 0)
        self.assertEqual(player.clip.id, a)
        queue.remove(b)
        await queue.task
        self.assertEqual(player.clip.id, a)
        player.report(a, 1, "ended", 1, 0)
        self.assertEqual(player.clip.id, c)
        self.assertEqual(calls, ["one", "two", "three"])

    async def test_streamed_wav_waits_for_complete_file(self):
        first = asyncio.Event()
        release = asyncio.Event()
        wav = voice.local.tone()

        async def source():
            yield Chunk(wav[:44])
            first.set()
            await release.wait()
            yield Chunk(wav[44:])

        async def synth(_):
            return source()

        player = Playback(lambda *_: None, lambda *_: None, lambda *_: None)
        queue = Broadcast(player, lambda: synth, lambda: True, lambda *_: None)
        self.addAsyncCleanup(queue.close)
        queue.enqueue("test", "neutral")
        await asyncio.wait_for(first.wait(), 1)
        self.assertIsNone(player.clip)
        release.set()
        await asyncio.wait_for(queue.task, 1)
        self.assertFalse(player.state()["streaming"])
        self.assertEqual(player.clip.audio, wav)

    async def test_chunk_timing_and_cancel(self):
        stop = asyncio.Event()

        async def source():
            try:
                yield Chunk(
                    b"ID3" + b"0" * 40, tuple((i / 10, "A" if i < 36 else "B") for i in range(40))
                )
                await asyncio.sleep(100)
            finally:
                stop.set()

        async def bind(_):
            return source()

        player = Playback(lambda *_: None, lambda *_: None, lambda *_: None)
        queue = Broadcast(player, lambda: bind, lambda: True, lambda *_: None)
        self.addAsyncCleanup(queue.close)
        token = await queue.speak("test", "neutral")
        self.assertIsInstance(player.clip.audio, Buffer)
        player.report(token, 0, "playing", 3.7, 0.2)
        self.assertEqual(player.caption, "BBBB")
        queue.stop()
        await asyncio.wait_for(stop.wait(), timeout=1)

    async def test_stream_failure_closes_mouth(self):
        gate = asyncio.Event()

        async def source():
            yield Chunk(b"ID3" + b"0" * 20)
            await gate.wait()
            raise OSError("disconnected")

        async def synth(_):
            return source()

        player = Playback(lambda *_: None, lambda *_: None, lambda *_: None)
        queue = Broadcast(player, lambda: synth, lambda: True, lambda *_: None)
        self.addAsyncCleanup(queue.close)
        token = await queue.speak("test", "neutral")
        player.report(token, 0, "playing", 0.1, 0.6)
        task = player.clip.audio.worker
        gate.set()
        await task
        self.assertEqual(player.phase, "failed")
        self.assertEqual(player.level, 0)


class Fixtures(unittest.TestCase):
    def test_bili_extensions(self):
        for cmd, d, kind in [
            ("LIKE_INFO_V3_CLICK", {"uname": "A"}, "like"),
            ("SUPER_CHAT_MESSAGE", {"message": "Hi", "user_info": {"uname": "A"}}, "chat"),
            ("GUARD_BUY", {"username": "A"}, "gift"),
        ]:
            item = normalize({"type": cmd, "data": {"data": d}})
            self.assertEqual((item.kind, item.user), (kind, "A"))

    def test_instance_keys_and_scenes(self):
        item = {"kind": "timer", "x": 0, "y": 0}
        layout = Layout(items=[item, dict(item, instance=2)])
        self.assertEqual(layout.items[-1].key, "timer_2")
        self.assertEqual(Scenes(layouts={"new": layout}).layouts["new"], layout)
        with self.assertRaises(ValueError):
            Layout(items=[dict(item, kind="timer_2"), dict(item, instance=2)])
        with self.assertRaises(ValueError):
            Scenes(layouts={"": layout})

    def test_diagnostics_redact_values(self):
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaises(ValueError), diagnostics(Path(folder)):
                raise ValueError("private-value")
            log = (Path(folder) / "studio.log").read_text(encoding="utf8")
            self.assertIn("ValueError", log)
            self.assertNotIn("private-value", log)
