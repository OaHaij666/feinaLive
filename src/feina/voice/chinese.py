import base64
import json
from urllib.parse import urlsplit, urlunsplit
from uuid import uuid4

from .transport import MAX_AUDIO, download, packet_lines


async def doubao_chunks(client, r, key, text):
    headers = {"X-Api-Key": key, "X-Api-Resource-Id": r.model, "X-Api-Request-Id": str(uuid4())}
    payload = {
        "user": {"uid": "feinalive"},
        "req_params": {
            "text": text,
            "speaker": r.voice,
            "audio_params": {"format": "mp3", "sample_rate": 24000},
        },
    }
    size = 0
    async with client.stream(
        "POST", r.url + "/api/v3/tts/unidirectional/sse", headers=headers, json=payload
    ) as response:
        response.raise_for_status()
        async for line in packet_lines(response):
            if not line.startswith("data:") or not line[5:].strip():
                continue
            event = json.loads(line[5:])
            code = event.get("code")
            if code == 20000000 and size:
                return
            if code != 0:
                raise ValueError("豆包语音合成失败，请确认资源 ID 与音色匹配")
            if event.get("data"):
                chunk = base64.b64decode(event["data"], validate=True)
                size += len(chunk)
                if size <= MAX_AUDIO:
                    yield chunk
            if size > MAX_AUDIO:
                raise ValueError("返回音频过大")
    raise ValueError("豆包语音流不完整")


async def qwen(client, r, key, text):
    raw = await download(
        client,
        "POST",
        r.url + "/services/aigc/multimodal-generation/generation",
        headers={"Authorization": "Bearer " + key},
        limit=65536,
        json={"model": r.model, "input": {"text": text, "voice": r.voice, "language_type": "Auto"}},
    )
    try:
        url = json.loads(raw)["output"]["audio"]["url"]
        parsed = urlsplit(url)
        host = parsed.hostname or ""
        if (
            parsed.scheme not in ("http", "https")
            or not host.endswith(".aliyuncs.com")
            or parsed.username is not None
            or parsed.fragment
            or parsed.port not in (None, 443)
        ):
            raise ValueError
    except (KeyError, TypeError, AttributeError, ValueError) as exc:
        raise ValueError("服务未返回受支持的阿里云音频地址") from exc
    # The OSS signature covers URL parameters. Use the same signed path over TLS.
    return await download(client, "GET", urlunsplit(parsed._replace(scheme="https")))
