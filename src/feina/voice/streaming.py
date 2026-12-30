"""Streaming provider adapters. Alignment is optional and measured in seconds."""

import base64
import json
import math
from contextlib import aclosing
from dataclasses import dataclass
from urllib.parse import quote

from .chinese import doubao_chunks
from .transport import packet_lines


@dataclass(frozen=True)
class Chunk:
    data: bytes
    marks: tuple[tuple[float, str], ...] = ()


async def doubao(client, route, key, text):
    async with aclosing(doubao_chunks(client, route, key, text)) as source:
        async for data in source:
            yield Chunk(data)


async def openai(client, route, key, text):
    headers = {"Authorization": "Bearer " + key} if key else {}
    body = {"model": route.model, "voice": route.voice, "input": text, "response_format": "mp3"}
    async with client.stream(
        "POST", route.url + "/audio/speech", headers=headers, json=body
    ) as response:
        response.raise_for_status()
        async for data in response.aiter_bytes():
            if data:
                yield Chunk(data)


async def eleven(client, route, key, text):
    path = "/text-to-speech/" + quote(route.voice, safe="") + "/stream/with-timestamps"
    headers = {"xi-api-key": key}
    body = {"model_id": route.model, "text": text}
    async with client.stream("POST", route.url + path, headers=headers, json=body) as response:
        response.raise_for_status()
        end = 0.0
        async for line in packet_lines(response):
            if not line.strip():
                continue
            packet = json.loads(line)
            data = base64.b64decode(packet["audio_base64"], validate=True)
            marks = []
            alignment = packet.get("alignment") or {}
            starts = alignment.get("character_start_times_seconds", [])
            offset = end if starts and starts[0] < end - 0.01 else 0.0
            for char, start, stop in zip(
                alignment.get("characters", []),
                starts,
                alignment.get("character_end_times_seconds", []),
                strict=True,
            ):
                if not (math.isfinite(stop) and 0 <= start <= stop and isinstance(char, str)):
                    raise ValueError("语音时间标记无效")
                marks.append((start + offset, char))
                end = max(end, stop + offset)
            yield Chunk(data, tuple(marks))
