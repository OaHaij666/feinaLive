import asyncio
import sys
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import aclosing
from dataclasses import dataclass, replace
from functools import partial
from typing import Protocol

from pydantic import Field, model_validator

from feina.config import Route
from feina.config.catalog import Preset

from . import chinese, local, protocols, realtime, streaming
from .audio import describe
from .audio import media_type as media_type
from .transport import MAX_AUDIO, collect

type Audio = tuple[bytes, str] | AsyncIterator[streaming.Chunk]


class Synthesizer(Protocol):
    def bind(self) -> Callable[[str], Awaitable[Audio]]: ...

    async def synthesize(self, text: str) -> tuple[bytes, str]: ...

    def validate_text(self, text: str) -> None: ...


class VoiceRoute(Route):
    streaming: bool = False
    prefetch: bool = False
    favorites: list[str] = Field(default_factory=list, max_length=32)

    @model_validator(mode="after")
    def check_options(self):
        if self.streaming and not streaming_adapter(self):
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
    "openai": Preset(
        "OpenAI Speech（旧接口）", "openai", "https://api.openai.com/v1", "gpt-4o-mini-tts", "coral"
    ),
    "openai-realtime": Preset(
        "OpenAI Realtime", "realtime", "https://api.openai.com/v1", "gpt-realtime-2.1-mini", "coral"
    ),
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


async def windows(client, r, key, text):
    worker = asyncio.create_task(asyncio.to_thread(local.sapi, text, r.voice))
    cancelled = False
    while not worker.done():
        try:
            await asyncio.shield(worker)
        except asyncio.CancelledError:
            cancelled = True
        except Exception:
            break
    if cancelled:
        if not worker.cancelled():
            worker.exception()
        raise asyncio.CancelledError
    return worker.result()


async def tone(client, r, key, text):
    return local.tone()


@dataclass(frozen=True)
class Adapter:
    buffered: Callable
    stream: Callable | None = None
    max_chars: int | None = None


async def doubao(client, route, key, text):
    return await collect(streaming.doubao(client, route, key, text))


PROTOCOLS = {
    "sapi": Adapter(windows),
    "tone": Adapter(tone),
    "openai": Adapter(protocols.openai, streaming.openai),
    "realtime": Adapter(realtime.synthesize),
    "azure": Adapter(protocols.azure),
    "minimax": Adapter(protocols.minimax),
    "doubao": Adapter(doubao, streaming.doubao),
    "qwen": Adapter(chinese.qwen, max_chars=600),
    "eleven": Adapter(protocols.eleven, streaming.eleven),
}


def streaming_adapter(route):
    option = PRESETS.get(route.provider)
    return PROTOCOLS[option.protocol].stream if option else None


PRESETS = {
    name: replace(item, features=("stream",) if PROTOCOLS[item.protocol].stream else ())
    for name, item in PRESETS.items()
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
        self.validate(route, text)
        if route.streaming:
            return self.stream(route, text)
        return await self._synthesize(route, text)

    def validate_text(self, text):
        self.validate(self.route(), text)

    def validate(self, route, text):
        option = PRESETS.get(route.provider)
        limit = PROTOCOLS[option.protocol].max_chars if option else None
        if limit and len(text) > limit:
            raise ValueError(f"当前语音服务每次最多接受 {limit} 字符")

    async def stream(self, route, text):
        self.validate(route, text)
        adapter, key = self.catalog.resolve(route)
        if adapter.stream is None:
            raise ValueError("当前服务不支持流式语音")
        size = marks = 0
        async with self.limit, aclosing(adapter.stream(self.client, route, key, text)) as source:
            async for chunk in source:
                size += len(chunk.data)
                marks += len(chunk.marks)
                if size > MAX_AUDIO or marks > 16000:
                    raise ValueError("语音流过大")
                yield chunk
            if not size:
                raise ValueError("语音流未返回音频")

    async def synthesize(self, text):
        return await self._synthesize(self.route(), text)

    async def _synthesize(self, route, text):
        self.validate(route, text)
        adapter, key = self.catalog.resolve(route)
        async with self.limit:
            data = await adapter.buffered(self.client, route, key, text)
        if len(data) > MAX_AUDIO:
            raise ValueError("语音过大")
        return data, describe(data).mime
