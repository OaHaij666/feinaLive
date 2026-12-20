import base64
import json
from urllib.parse import urlsplit
from uuid import uuid4


async def doubao(client, r, key, text):
    return b"".join([chunk async for chunk in doubao_chunks(client, r, key, text)])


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
        async for line in response.aiter_lines():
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
                if size <= 32 * 1024 * 1024:
                    yield chunk
            if size > 32 * 1024 * 1024:
                raise ValueError("返回音频过大")
    raise ValueError("豆包语音流不完整")


async def qwen(client, r, key, text):
    response = await client.post(
        r.url + "/services/aigc/multimodal-generation/generation",
        headers={"Authorization": "Bearer " + key},
        json={"model": r.model, "input": {"text": text, "voice": r.voice, "language_type": "Auto"}},
    )
    url = response.raise_for_status().json()["output"]["audio"]["url"]
    parsed = urlsplit(url)
    if (
        parsed.scheme != "https"
        or not (parsed.hostname or "").endswith(".aliyuncs.com")
        or parsed.username is not None
    ):
        raise ValueError("服务未返回受支持的音频地址")
    return (await client.get(url)).raise_for_status().content
