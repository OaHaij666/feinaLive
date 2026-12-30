import asyncio
import base64
import io
import json
import threading
import unittest
import wave
from contextlib import aclosing
from unittest.mock import patch

import httpx
from keyring.errors import NoKeyringError
from websockets.asyncio.server import serve

from feina import embedding, text, voice
from feina.config import endpoint
from feina.config.catalog import Catalog
from feina.plugins.models import Requests, Speech
from feina.voice.transport import download
from tests.test_providers import DummyVault
from tests.test_text import choice, events


def route(module, provider):
    p = module.PRESETS[provider]
    cls = {text: text.TextRoute, voice: voice.VoiceRoute, embedding: embedding.EmbeddingRoute}[
        module
    ]
    return cls(provider=provider, url=p.url, model=p.model, voice=p.voice)


def catalog(module, vault=None):
    return Catalog(module.__name__, module.PRESETS, module.PROTOCOLS, vault or DummyVault())


class Segments(httpx.AsyncByteStream):
    def __init__(self, *chunks):
        self.chunks = chunks
        self.closed = False

    async def __aiter__(self):
        for chunk in self.chunks:
            yield chunk

    async def aclose(self):
        self.closed = True


class GenerationAdapters(unittest.IsolatedAsyncioTestCase):
    async def test_text_rejects_large_json_and_sse_before_parsing(self):
        cases = (
            (False, "application/json", Segments(b"{" + b" " * 120, b" " * 140)),
            (True, "text/event-stream", Segments(b"data: " + b"a" * 20, b"a" * 40)),
        )
        current = route(text, "openai")
        for stream, mime, body in cases:
            with self.subTest(stream=stream):
                transport = httpx.MockTransport(
                    lambda _, mime=mime, body=body: httpx.Response(
                        200, headers={"content-type": mime}, stream=body
                    )
                )
                async with httpx.AsyncClient(transport=transport) as client:
                    service = text.Generation(client, lambda: current, catalog(text))
                    req = text.Request((text.Message(role="user", text="fixture"),))
                    with (
                        patch("feina.text.service.MAX_RESPONSE", 240),
                        patch("feina.text.service.MAX_LINE", 45),
                        self.assertRaisesRegex(ValueError, "大小限制"),
                    ):
                        if stream:
                            async with aclosing(service.stream(req)) as output:
                                await anext(output)
                        else:
                            await service.complete(req)
                self.assertTrue(body.closed)

    async def test_deepseek_replays_private_continuation_and_validates_json_mode(self):
        sent = []

        def respond(http):
            sent.append(json.loads(http.content))
            if len(sent) == 1:
                call = {
                    "index": 0,
                    "id": "call",
                    "function": {"name": "f0_lookup", "arguments": "{}"},
                }
                return events(
                    choice(
                        {"tool_calls": [call], "reasoning_content": "provider-state"}, "tool_calls"
                    )
                )
            return httpx.Response(
                200,
                json={
                    "choices": [
                        {"message": {"content": '{"answer":"ok"}'}, "finish_reason": "stop"}
                    ]
                },
            )

        current = route(text, "deepseek")
        function = text.Function("lookup", "read", {"type": "object"})
        schema = {
            "type": "object",
            "properties": {"answer": {"type": "string"}},
            "required": ["answer"],
        }
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
            service = text.Generation(client, lambda: current, catalog(text))
            request = text.Request(
                (text.Message(role="user", text="question"),),
                tools=(function,),
                output_schema=schema,
            )
            replies = [event async for event in service.stream(request)]
            reply = replies[-1]
            self.assertEqual(len(replies), 1)
            self.assertEqual(sent[0]["response_format"], {"type": "json_object"})
            self.assertIn("JSON", sent[0]["messages"][0]["content"])
            result = text.ToolResult(
                id=reply.calls[0].id, name="lookup", arguments={}, result="yes"
            )
            followup = text.Request(
                request.messages,
                tools=(function,),
                output_schema=schema,
                batches=(text.ToolBatch((result,), continuation=reply.continuation),),
            )
            self.assertEqual((await service.complete(followup)).structured, {"answer": "ok"})
            self.assertEqual(sent[1]["messages"][-2]["reasoning_content"], "provider-state")
            current = route(text, "openai")
            with self.assertRaisesRegex(ValueError, "路由已变化"):
                await service.complete(followup)
            self.assertEqual(len(sent), 2)

    async def test_strict_schema_capabilities_and_incomplete_sse(self):
        sent = []

        def respond(http):
            sent.append(json.loads(http.content))
            return httpx.Response(
                200,
                headers={"content-type": "text/event-stream"},
                text="data: " + json.dumps(choice({"content": "ok"}, "stop")) + "\n\n",
            )

        current = route(text, "openai")
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
            service = text.Generation(client, lambda: current, catalog(text))
            messages = (text.Message(role="user", text="question"),)
            with self.assertRaisesRegex(ValueError, "additionalProperties"):
                await service.complete(text.Request(messages, output_schema={"type": "object"}))
            current = route(text, "gemini").model_copy(update={"model": "gemini-2.5-flash-lite"})
            with self.assertRaisesRegex(ValueError, "不能同时"):
                await service.complete(
                    text.Request(
                        messages,
                        tools=(text.Function("find", "find", {}),),
                        output_schema={"type": "object"},
                    )
                )
            self.assertFalse(sent)
            current = route(text, "openai")
            async with aclosing(service.stream(text.Request(messages))) as stream:
                self.assertEqual(await anext(stream), "ok")
                with self.assertRaisesRegex(ValueError, "提前结束"):
                    await anext(stream)

    async def test_compatible_schema_and_tool_stream_completion(self):
        def respond(http):
            body = json.loads(http.content)
            if body.get("stream"):
                name = body["tools"][0]["function"]["name"]
                call = {"id": "call", "function": {"name": name, "arguments": "{}"}}
                return httpx.Response(
                    200,
                    headers={"content-type": "text/event-stream"},
                    text="data: "
                    + json.dumps(choice({"tool_calls": [call]}, "tool_calls"))
                    + "\n\n",
                )
            self.assertNotIn("strict", body["response_format"]["json_schema"])
            return httpx.Response(200, json={"choices": [{"message": {"content": "{}"}}]})

        current = route(text, "custom")
        messages = (text.Message(role="user", text="question"),)
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
            service = text.Generation(client, lambda: current, catalog(text))
            reply = await service.complete(text.Request(messages, output_schema={"type": "object"}))
            self.assertEqual(reply.structured, {})
            request = text.Request(messages, tools=(text.Function("find", "find", {}),))
            async with aclosing(service.stream(request)) as stream:
                with self.assertRaisesRegex(ValueError, "提前结束"):
                    await anext(stream)


class EmbeddingAdapters(unittest.IsolatedAsyncioTestCase):
    async def test_batch_dialects_order_and_validation(self):
        paths = {
            "openai": "/v1/embeddings",
            "qwen": "/compatible-mode/v1/embeddings",
            "ollama": "/api/embed",
            "gemini": "/v1beta/models/gemini-embedding-2:batchEmbedContents",
        }
        for provider, path in paths.items():
            with self.subTest(provider=provider):
                seen = []
                expected = [[float(i), 0.0] for i in range(13)]

                def respond(http, path=path, provider=provider, expected=expected, seen=seen):
                    self.assertEqual(http.url.path, path)
                    body = json.loads(http.content)
                    if provider == "gemini":
                        self.assertEqual(http.headers["x-goog-api-key"], "test-only")
                        self.assertTrue(
                            all(x["outputDimensionality"] == 2 for x in body["requests"])
                        )
                        values = [x["content"]["parts"][0]["text"] for x in body["requests"]]
                        result = {"embeddings": [{"values": expected[int(i)]} for i in values]}
                    else:
                        values = body["input"]
                        self.assertEqual(body["dimensions"], 2)
                        if provider == "ollama":
                            self.assertIs(body["truncate"], False)
                            result = {"embeddings": [expected[int(i)] for i in values]}
                        else:
                            result = {
                                "data": [
                                    {"index": n, "embedding": expected[int(i)]}
                                    for n, i in reversed(list(enumerate(values)))
                                ]
                            }
                    seen.append(len(values))
                    return httpx.Response(200, json=result)

                current = route(embedding, provider).model_copy(update={"dimensions": 2})
                async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
                    service = embedding.Embeddings(
                        client, lambda current=current: current, catalog(embedding)
                    )
                    batch = await service.embed(tuple(map(str, range(13))))
                self.assertEqual(seen, [10, 3] if provider == "qwen" else [13])
                self.assertEqual(batch.vectors, tuple(map(tuple, expected)))
                self.assertEqual(batch.dimensions, 2)

        current = route(embedding, "openai")
        for raw in (
            '{"data":[{"index":0,"embedding":[NaN]}]}',
            '{"data":[{"index":0,"embedding":[true]}]}',
            '{"data":[{"index":1,"embedding":[1]}]}',
        ):
            async with httpx.AsyncClient(
                transport=httpx.MockTransport(lambda _, raw=raw: httpx.Response(200, content=raw))
            ) as client:
                service = embedding.Embeddings(client, lambda: current, catalog(embedding))
                with self.assertRaises(ValueError):
                    await service.embed(("test",))


class VoiceAdapters(unittest.IsolatedAsyncioTestCase):
    async def test_voice_rejects_oversized_stream_frames_before_decoding(self):
        for provider, prefix in (("doubao", b"data: "), ("eleven", b"")):
            with self.subTest(provider=provider):
                body = Segments(prefix + b"a" * (1024 * 1024), b"a" * (1024 * 1024 + 1))
                transport = httpx.MockTransport(
                    lambda _, body=body: httpx.Response(200, stream=body)
                )
                current = route(voice, provider)
                async with httpx.AsyncClient(transport=transport) as client:
                    speech = voice.Speech(client, lambda current=current: current, catalog(voice))
                    async with aclosing(speech.stream(current, "sample")) as chunks:
                        with self.assertRaisesRegex(ValueError, "大小限制"):
                            await anext(chunks)
                self.assertTrue(body.closed)

    async def test_realtime_produces_wav_and_checks_completion(self):
        completion = "completed"

        async def handler(socket):
            self.assertEqual(socket.request.path, "/v1/realtime?model=gpt-realtime-2.1-mini")
            self.assertEqual(socket.request.headers["Authorization"], "Bearer test-only")
            event = json.loads(await socket.recv())
            self.assertEqual(event["type"], "response.create")
            self.assertEqual(event["response"]["audio"]["output"]["format"]["rate"], 24000)
            payload = base64.b64encode(b"\x01\x00\x02\x00").decode()
            await socket.send(json.dumps({"type": "response.output_audio.delta", "delta": payload}))
            await socket.send(
                json.dumps({"type": "response.done", "response": {"status": completion}})
            )

        async with serve(handler, "127.0.0.1", 0) as server:
            port = server.sockets[0].getsockname()[1]
            current = route(voice, "openai-realtime").model_copy(
                update={"url": f"http://127.0.0.1:{port}/v1"}
            )
            service = voice.Speech(None, lambda: current, catalog(voice))
            data, mime = await service.synthesize("你好")
            self.assertEqual(mime, "audio/wav")
            with wave.open(io.BytesIO(data), "rb") as wav:
                self.assertEqual((wav.getframerate(), wav.getnframes()), (24000, 2))
            completion = "incomplete"
            with self.assertRaisesRegex(ValueError, "未完整生成"):
                await service.synthesize("你好")

    async def test_qwen_uses_tls_for_signed_url_and_validates_before_request(self):
        sent = []
        data = voice.local.tone()

        def respond(http):
            sent.append(str(http.url))
            if http.method == "POST":
                return httpx.Response(
                    200,
                    json={
                        "output": {
                            "audio": {
                                "url": "http://test.oss-cn-beijing.aliyuncs.com/audio.wav?Signature=fixture%2B1"
                            }
                        }
                    },
                )
            self.assertNotIn("authorization", http.headers)
            self.assertEqual(http.url.query, b"Signature=fixture%2B1")
            return httpx.Response(200, content=data)

        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
            current = route(voice, "qwen")
            service = voice.Speech(client, lambda: current, catalog(voice))
            with self.assertRaisesRegex(ValueError, "600"):
                await service.synthesize("字" * 601)
            self.assertEqual(sent, [])
            self.assertEqual(await service.synthesize("你好"), (data, "audio/wav"))
            self.assertTrue(sent[-1].startswith("https://"))
            with self.assertRaisesRegex(ValueError, "不完整"):
                voice.describe(data[:44])

    async def test_stream_closes_provider_before_draining(self):
        closing, release = asyncio.Event(), asyncio.Event()

        class Body(httpx.AsyncByteStream):
            async def __aiter__(self):
                yield b"test"

            async def aclose(self):
                closing.set()
                await release.wait()

        current = route(voice, "compatible").model_copy(update={"streaming": True})
        requests = Requests()
        transport = httpx.MockTransport(lambda _: httpx.Response(200, stream=Body()))
        async with httpx.AsyncClient(transport=transport) as client:
            service = Speech(requests, client, lambda: current, catalog(voice))
            source = await service.bind()("first")
            self.assertEqual((await anext(source)).data, b"test")
            pending = asyncio.create_task(source.aclose())
            try:
                await asyncio.wait_for(closing.wait(), 2)
                self.assertEqual(requests.count, 1)
            finally:
                release.set()
                await pending
            await requests.close()
            self.assertEqual(requests.count, 0)

    async def test_buffered_limit_stops_upstream_reads(self):
        yielded = 0

        class Body(httpx.AsyncByteStream):
            async def __aiter__(self):
                nonlocal yielded
                for _ in range(5):
                    yielded += 1
                    yield b"a" * 65536

        transport = httpx.MockTransport(lambda _: httpx.Response(200, stream=Body()))
        async with httpx.AsyncClient(transport=transport) as client:
            with self.assertRaisesRegex(ValueError, "过大"):
                await download(client, "GET", "http://127.0.0.1/fixture", limit=65536)
        self.assertEqual(yielded, 2)

    async def test_native_cancellation_holds_request_and_slot(self):
        loop = asyncio.get_running_loop()
        entered, release = asyncio.Event(), threading.Event()

        def synthesize(*_):
            loop.call_soon_threadsafe(entered.set)
            release.wait(5)
            return b"unused"

        r = voice.VoiceRoute(provider="sapi")
        requests = Requests()
        service = Speech(requests, None, lambda: r, catalog(voice))
        with patch.object(voice.local, "sapi", synthesize):
            worker = asyncio.create_task(service.synthesize("sample"))
            try:
                await asyncio.wait_for(entered.wait(), 2)
                worker.cancel()
                await asyncio.sleep(0)
                self.assertFalse(worker.done())
                self.assertEqual(requests.count, 1)
            finally:
                release.set()
            with self.assertRaises(asyncio.CancelledError):
                await worker
            self.assertEqual(requests.count, 0)


class ConfigAdapters(unittest.TestCase):
    def test_address_disabled_and_optional_credentials(self):
        for url in (
            "http://localhost:bad/v1",
            "https://example.com:65536/v1",
            "https://example.com:0/v1",
        ):
            with self.subTest(url=url), self.assertRaises(ValueError):
                endpoint(url)
        vault = DummyVault()
        with patch.object(vault, "read", side_effect=NoKeyringError):
            settings = catalog(text, vault)
            self.assertEqual(settings.validate(text.TextRoute()).protocol, "none")
            self.assertEqual(settings.resolve(route(text, "ollama"))[1], "")
            with self.assertRaisesRegex(ValueError, "系统凭据库不可用"):
                settings.resolve(route(text, "openai"))
