import base64
import io
import json
import wave
from urllib.parse import urlencode, urlsplit, urlunsplit

from websockets.asyncio.client import connect
from websockets.exceptions import WebSocketException

from .transport import MAX_AUDIO


async def synthesize(client, route, key, text):
    base = urlsplit(route.url)
    target = urlunsplit(
        (
            "wss" if base.scheme == "https" else "ws",
            base.netloc,
            base.path + "/realtime",
            urlencode({"model": route.model}),
            "",
        )
    )
    payload = {
        "type": "response.create",
        "response": {
            "output_modalities": ["audio"],
            "audio": {
                "output": {"format": {"type": "audio/pcm", "rate": 24000}, "voice": route.voice}
            },
            "instructions": "Read the supplied text aloud exactly as written.",
            "input": [
                {
                    "type": "message",
                    "role": "user",
                    "content": [{"type": "input_text", "text": text}],
                }
            ],
        },
    }
    pcm = bytearray()
    try:
        async with connect(
            target,
            additional_headers={"Authorization": "Bearer " + key},
            open_timeout=10,
            close_timeout=2,
            max_size=1048576,
        ) as connection:
            await connection.send(json.dumps(payload))
            async for raw in connection:
                event = json.loads(raw)
                match event.get("type"):
                    case "error":
                        raise ValueError("OpenAI Realtime 语音请求失败，请检查配置")
                    case "response.output_audio.delta":
                        delta = base64.b64decode(event["delta"], validate=True)
                        if len(pcm) + len(delta) + 44 > MAX_AUDIO:
                            raise ValueError("语音响应过大")
                        pcm.extend(delta)
                    case "response.done":
                        if (
                            event.get("response", {}).get("status") != "completed"
                            or not pcm
                            or len(pcm) % 2
                        ):
                            raise ValueError("OpenAI Realtime 语音未完整生成")
                        break
            else:
                raise ValueError("OpenAI Realtime 语音流提前结束")
    except (OSError, WebSocketException) as exc:
        raise ValueError("OpenAI Realtime 语音连接失败") from exc
    output = io.BytesIO()
    with wave.open(output, "wb") as writer:
        writer.setparams((1, 2, 24000, 0, "NONE", "not compressed"))
        writer.writeframes(pcm)
    return output.getvalue()
