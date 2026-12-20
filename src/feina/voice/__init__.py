import asyncio
import sys
from collections.abc import Awaitable, Callable
from functools import partial
from typing import Protocol

from feina.config import Route
from feina.config.catalog import Preset

from . import chinese, local, protocols


class Synthesizer(Protocol):
    def bind(self) -> Callable[[str], Awaitable[tuple[bytes, str]]]: ...

    async def synthesize(self, text: str) -> tuple[bytes, str]: ...


class VoiceRoute(Route):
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


def media_type(data):
    if data[:4] == b"RIFF" and data[8:12] == b"WAVE":
        return "audio/wav"
    if data.startswith(b"ID3") or (len(data) > 2 and data[0] == 255 and data[1] & 224 == 224):
        return "audio/mpeg"
    raise ValueError("无法识别音频，请使用 WAV 或 MP3")


class Speech:
    def __init__(self, client, route, catalog):
        self.client = client
        self.route = route
        self.catalog = catalog
        self.limit = asyncio.Semaphore(2)

    def bind(self):
        # Pin the destination and voice, but never retain the credential in a queue.
        return partial(self._synthesize, self.route().model_copy())

    async def synthesize(self, text):
        return await self._synthesize(self.route(), text)

    async def _synthesize(self, r, text):
        fn, key = self.catalog.resolve(r)
        async with self.limit:
            data = await fn(self.client, r, key, text)
        return data, media_type(data)
