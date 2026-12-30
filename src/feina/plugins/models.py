"""Each provider activation owns its client and drains requests before closing it."""

import asyncio
from contextlib import aclosing, asynccontextmanager

import httpx

from feina import embedding, text, voice
from feina.config import Store
from feina.config.catalog import Credentials, Options, RouteSettings
from feina.kernel import Context, Plugin
from feina.text.providers import generation_model


class Requests:
    def __init__(self):
        self.closed = False
        self.count = 0
        self.idle = asyncio.Event()
        self.idle.set()

    @asynccontextmanager
    async def enter(self):
        if self.closed:
            raise RuntimeError("服务已停止")
        self.count += 1
        self.idle.clear()
        try:
            yield
        finally:
            self.count -= 1
            if not self.count:
                self.idle.set()

    async def close(self):
        self.closed = True
        async with asyncio.timeout(81):
            await self.idle.wait()

    async def stream(self, source):
        deadline = asyncio.get_running_loop().time() + 80
        async with self.enter(), aclosing(source):
            while True:
                # Bound upstream reads only. Do not cancel a caller while it handles a chunk.
                async with asyncio.timeout_at(deadline):
                    try:
                        item = await anext(source)
                    except StopAsyncIteration:
                        return
                yield item


class Generation(text.Generation):
    def __init__(self, requests, *args):
        super().__init__(*args)
        self.requests = requests

    async def complete(self, request):
        async with self.requests.enter(), asyncio.timeout(80):
            return await super().complete(request)

    def stream(self, request):
        return self.requests.stream(super().stream(request))


class Speech(voice.Speech):
    def __init__(self, requests, *args):
        super().__init__(*args)
        self.requests = requests

    async def synthesize(self, text):
        async with self.requests.enter(), asyncio.timeout(80):
            return await super().synthesize(text)

    def bind(self):
        synthesize = super().bind()

        async def run(text):
            async with self.requests.enter(), asyncio.timeout(80):
                value = await synthesize(text)
                return value if isinstance(value, tuple) else self.requests.stream(value)

        return run


async def provider(ctx, options, factory):
    store = ctx.require(Store)
    catalog = options.bind(ctx.require(Credentials), store.credential_account)
    # System certificate/proxy discovery can otherwise freeze playback on reactivation.
    pending = asyncio.create_task(asyncio.to_thread(httpx.AsyncClient, timeout=60))
    try:
        client = await asyncio.shield(pending)
    except asyncio.CancelledError:

        async def discard():
            await (await pending).aclose()

        ctx.dispose(discard)
        raise
    ctx.dispose(client.aclose)
    requests = Requests()
    ctx.dispose(requests.close)
    return factory(requests, client, lambda: store[options.kind], catalog)


class TextPlugin(Plugin):
    id = "text"
    requires = (Store, Credentials)
    provides = (text.Generator,)
    sections = {"text": text.TextRoute}
    options = Options("text", text.PRESETS, text.PROTOCOLS)
    settings_policies = {"text": RouteSettings(options, validate_model=generation_model)}

    async def setup(self, ctx: Context):
        ctx.provide(text.Generator, await provider(ctx, self.options, Generation))
        ctx.dispose(ctx.require(Store).bind("text", ready=lambda: not ctx.retiring))


class VoicePlugin(Plugin):
    id = "voice"
    requires = (Store, Credentials)
    provides = (voice.Synthesizer,)
    sections = {"voice": voice.VoiceRoute}
    options = Options("voice", voice.PRESETS, voice.PROTOCOLS)

    @staticmethod
    async def list_voices():
        return await asyncio.to_thread(voice.local.sapi)

    settings_policies = {"voice": RouteSettings(options, list_voices=list_voices)}

    async def setup(self, ctx: Context):
        ctx.provide(voice.Synthesizer, await provider(ctx, self.options, Speech))
        ctx.dispose(ctx.require(Store).bind("voice", ready=lambda: not ctx.retiring))


class Embeddings(embedding.Embeddings):
    def __init__(self, requests, *args):
        super().__init__(*args)
        self.requests = requests

    async def embed(self, texts):
        async with self.requests.enter(), asyncio.timeout(80):
            return await super().embed(texts)


class EmbeddingPlugin(Plugin):
    id = "embedding"
    requires = (Store, Credentials)
    provides = (embedding.Embedder,)
    sections = {"embedding": embedding.EmbeddingRoute}
    options = Options("embedding", embedding.PRESETS, embedding.PROTOCOLS)
    settings_policies = {"embedding": RouteSettings(options)}

    async def setup(self, ctx: Context):
        ctx.provide(embedding.Embedder, await provider(ctx, self.options, Embeddings))
        ctx.dispose(ctx.require(Store).bind("embedding", ready=lambda: not ctx.retiring))
