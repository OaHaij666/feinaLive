import asyncio
import sys
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import replace
from functools import partial
from typing import Protocol

from pydantic import Field, model_validator

from feina.config import Route
from feina.config.catalog import Preset

from . import chinese, local, protocols, streaming
from .audio import media_type as media_type

STREAMING = {"openai", "compatible", "eleven", "doubao"}

type Audio = tuple[bytes, str] | AsyncIterator[streaming.Chunk]


class Synthesizer(Protocol):
    def bind(self) -> Callable[[str], Awaitable[Audio]]: ...

    async def synthesize(self, text: str) -> tuple[bytes, str]: ...


class VoiceRoute(Route):
    streaming: bool = False
    prefetch: bool = False
    favorites: list[str] = Field(default_factory=list, max_length=32)

    @model_validator(mode="after")
    def check_options(self):
        if self.streaming and self.provider not in STREAMING:
            raise ValueError("所选语音服务没有流式适配器")
        if any(not v or len(v) > 128 for v in self.favorites):
            raise ValueError("音色名称无效")
        return self

    provider: str = "sapi" if sys.platform == "win32" else "tone"


PRESETS = {
    "sapi": Preset(
        "Windows 系统音色", "sapi", needs_key=False, capabilities=("本地合成", "音色选择")
    ),
    "tone": Preset("校准音 · 非语音", "tone", needs_key=False),
    "openai": Preset("OpenAI", "openai", "https://api.openai.com/v1", "gpt-4o-mini-tts", "coral"),
    "compatible": Preset(
        "OpenAI 兼容", "openai", "http://127.0.0.1:8000/v1", "tts-1", "alloy", False
    ),
    "azure": Preset(
        "Azure Speech",
        "azure",
        "https://eastasia.tts.speech.microsoft.com",
        voice="zh-CN-XiaoxiaoNeural",
    ),
    "doubao": Preset(
        "豆包语音 V3",
        "doubao",
        "https://openspeech.bytedance.com",
        "seed-tts-2.0",
        "zh_female_vv_uranus_bigtts",
    ),
    "qwen": Preset(
        "通义千问", "qwen", "https://dashscope.aliyuncs.com/api/v1", "qwen3-tts-flash", "Cherry"
    ),
    "minimax": Preset(
        "MiniMax", "minimax", "https://api.minimaxi.com/v1", "speech-02-hd", "female-shaonv"
    ),
    "eleven": Preset(
        "ElevenLabs",
        "eleven",
        "https://api.elevenlabs.io/v1",
        "eleven_multilingual_v2",
        "JBFqnCBsd6RMkjVDRZzb",
    ),
}

for _name, _option in tuple(PRESETS.items()):
    if _name in STREAMING:
        PRESETS[_name] = replace(_option, features=("stream",))


async def windows(client, r, key, text):
    return await asyncio.to_thread(local.sapi, text, r.voice)


async def tone(client, r, key, text):
    return await asyncio.to_thread(local.tone)


PROTOCOLS = {
    "sapi": windows,
    "tone": tone,
    "openai": protocols.openai,
    "azure": protocols.azure,
    "minimax": protocols.minimax,
    "doubao": chinese.doubao,
    "qwen": chinese.qwen,
    "eleven": protocols.eleven,
}


class Speech:
    def __init__(self, client, route, catalog):
        self.client = client
        self.route = route
        self.catalog = catalog
        self.limit = asyncio.Semaphore(2)

    def bind(self):
        # Pin the destination and voice, but never retain the credential in a queue.
        route = self.route().model_copy()
        return partial(self._bound, route)

    async def _bound(self, route, text):
        if route.streaming:
            return self.stream(route, text)
        return await self._synthesize(route, text)

    async def stream(self, route, text):
        if route.provider not in STREAMING:
            raise ValueError("当前服务不支持流式语音")
        _, key = self.catalog.resolve(route)
        size = marks = 0
        async with self.limit:
            async for chunk in streaming.stream(self.client, route, key, text):
                size += len(chunk.data)
                marks += len(chunk.marks)
                if size > 32 * 1024 * 1024 or marks > 16000:
                    raise ValueError("语音流过大")
                yield chunk

    async def synthesize(self, text):
        return await self._synthesize(self.route(), text)

    async def _synthesize(self, r, text):
        fn, key = self.catalog.resolve(r)
        async with self.limit:
            data = await fn(self.client, r, key, text)
        if len(data) > 32 * 1024 * 1024:
            raise ValueError("语音过大")
        return data, media_type(data)
