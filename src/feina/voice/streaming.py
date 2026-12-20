"""Streaming provider adapters. Alignment is optional and measured in seconds."""

import base64
import json
import math
from dataclasses import dataclass
from urllib.parse import quote

from .chinese import doubao_chunks


@dataclass(frozen=True)
class Chunk:
    data: bytes
    marks: tuple[tuple[float, str], ...] = ()


async def stream(client, r, key, text):
    if r.provider == "doubao":
        async for data in doubao_chunks(client, r, key, text):
            yield Chunk(data)
        return
    if r.provider == "eleven":
        path = "/text-to-speech/" + quote(r.voice, safe="") + "/stream/with-timestamps"
        headers = {"xi-api-key": key}
        body = {"model_id": r.model, "text": text}
    else:
        path = "/audio/speech"
        headers = {"Authorization": "Bearer " + key} if key else {}
        body = {"model": r.model, "voice": r.voice, "input": text, "response_format": "mp3"}
    async with client.stream("POST", r.url + path, headers=headers, json=body) as response:
        response.raise_for_status()
        if r.provider != "eleven":
            async for data in response.aiter_bytes():
                if data:
                    yield Chunk(data)
            return
        end = 0.0
        async for line in response.aiter_lines():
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
