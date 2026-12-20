import asyncio
import base64
import io
import json
import os
import socket
import unittest
from pathlib import Path

import httpx
import uvicorn
from PIL import Image, ImageChops

from feina import text, voice
from feina.avatar import Pose
from feina.config.catalog import Catalog
from feina.tools import Registry
from feina.tools.mcp import Connections


class DummyVault:
    def read(self, name):
        return "test-only"


class Providers(unittest.IsolatedAsyncioTestCase):
    async def test_protocols(self):
        data = voice.local.tone()

        def serve(req):
            path = req.url.path
            if path.endswith("/chat/completions"):
                return httpx.Response(200, json={"choices": [{"message": {"content": "answer"}}]})
            if path.endswith("/messages"):
                return httpx.Response(200, json={"content": [{"type": "text", "text": "answer"}]})
            if path.endswith(":generateContent"):
                return httpx.Response(
                    200, json={"candidates": [{"content": {"parts": [{"text": "answer"}]}}]}
                )
            if path.endswith("/unidirectional/sse"):
                chunk = json.dumps({"code": 0, "data": base64.b64encode(data).decode()})
                return httpx.Response(
                    200, text="data: " + chunk + '\n\ndata: {"code":20000000}\n\n'
                )
            if path.endswith("/multimodal-generation/generation"):
                return httpx.Response(
                    200,
                    json={
                        "output": {
                            "audio": {"url": "https://voice.oss-cn-beijing.aliyuncs.com/test.wav"}
                        }
                    },
                )
            if path.endswith("/test.wav"):
                self.assertNotIn("Authorization", req.headers)
            if path.endswith("/t2a_v2"):
                return httpx.Response(200, json={"data": {"audio": data.hex()}})
            if path.endswith("/cognitiveservices/v1"):
                self.assertIn(b"&amp;", req.content)
            return httpx.Response(200, content=data)

        async with httpx.AsyncClient(transport=httpx.MockTransport(serve)) as client:
            for module, route, service in [
                (text, text.TextRoute, text.Generation),
                (voice, voice.VoiceRoute, voice.Speech),
            ]:
                catalog = Catalog(module.__name__, module.PRESETS, module.PROTOCOLS, DummyVault())
                for name, opt in module.PRESETS.items():
                    if not opt.url:
                        continue
                    with self.subTest(name=name):
                        r = route(provider=name, url=opt.url, model=opt.model, voice=opt.voice)
                        if opt.model_hint:
                            with self.assertRaises(ValueError):
                                catalog.validate(r)
                            r = r.model_copy(update={"model": "ep-test"})
                        instance = service(client, lambda r=r: r, catalog)
                        if module is text:
                            self.assertEqual(await instance.generate("hello", "system"), "answer")
                        else:
                            self.assertEqual(
                                await instance.synthesize("A & B"), (data, "audio/wav")
                            )

    async def test_queued_voice_does_not_follow_later_provider_changes(self):
        from unittest.mock import Mock

        route = voice.VoiceRoute(provider="tone")
        catalog = Mock()
        catalog.resolve.return_value = (voice.tone, "")
        speech = voice.Speech(None, lambda: route, catalog)
        queued = speech.bind()
        route = voice.VoiceRoute(provider="custom")
        await queued("first")
        self.assertEqual(catalog.resolve.call_args.args[0].provider, "tone")
        await speech.synthesize("second")
        self.assertEqual(catalog.resolve.call_args.args[0].provider, "custom")

    async def test_mcp_local_http(self):
        from mcp.server.fastmcp import FastMCP

        local = FastMCP("Rehearsal", stateless_http=True, json_response=True)

        @local.tool()
        def echo(value: str) -> str:
            return "received " + value

        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
            server = uvicorn.Server(
                uvicorn.Config(local.streamable_http_app(), log_level="error", access_log=False)
            )
            task = asyncio.create_task(server.serve(sockets=[sock]))
            registry = Registry()
            group = Connections(registry)
            try:
                async with asyncio.timeout(15):
                    while not server.started:
                        await asyncio.sleep(0.04)
                    await group.replace({"game": f"http://127.0.0.1:{port}/mcp"})
                    while not registry.describe():
                        await asyncio.sleep(0.05)
                    result = await registry.invoke("mcp.game.echo", {"value": "OK"})
                    self.assertIn("received OK", str(result))
                    await group.replace({})
                    self.assertEqual(registry.describe(), [])
            finally:
                await group.replace({})
                server.should_exit = True
                await task


@unittest.skipUnless(os.getenv("FEINA_TEST_THA") == "1", "requires optional weights")
class Portrait(unittest.TestCase):
    def test_lossless_bgra_frames(self):
        import numpy as np

        from feina.avatar.png import encode_frame

        raw = np.random.default_rng(191).integers(0, 256, (512, 512, 4), dtype=np.uint8)
        source = raw.copy()
        with Image.open(io.BytesIO(encode_frame(raw))) as frame:
            self.assertEqual(frame.mode, "RGBA")
            np.testing.assert_array_equal(np.asarray(frame), source[:, :, [2, 1, 0, 3]])
        np.testing.assert_array_equal(raw, source)
        with self.assertRaises(ValueError):
            encode_frame(raw[:256])

    def test_real_episodes(self):
        from feina.avatar.tha import THA

        root = Path(__file__).resolve().parents[1]
        renderer = THA(root / "var/tha", root / "web/portrait/feina.png")

        def draw(level, blink):
            return renderer.render(Pose(level, blink, "neutral", "none", 1, 0))

        rest = draw(0, 0)
        self.assertIs(draw(0, 0), rest)
        for value, region in [
            (draw(1, 0), (235, 154, 258, 170)),
            (draw(0, 1), (211, 128, 280, 148)),
        ]:
            frames = [
                Image.open(io.BytesIO(frame)).convert("RGB").crop(region) for frame in (rest, value)
            ]
            diff = ImageChops.difference(*frames).convert("L")
            self.assertGreater(sum(diff.histogram()[24:]), 15)
