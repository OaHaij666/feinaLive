import json
from urllib.parse import quote
from xml.sax.saxutils import escape, quoteattr

from .transport import MAX_AUDIO, download


async def openai(client, r, key, text):
    return await download(
        client,
        "POST",
        r.url + "/audio/speech",
        headers={"Authorization": "Bearer " + key} if key else {},
        json=dict(model=r.model, input=text, voice=r.voice, response_format="mp3"),
    )


async def azure(client, r, key, text):
    body = f'<speak version="1.0" xmlns="http://www.w3.org/2001/10/synthesis" xml:lang="zh-CN"><voice name={quoteattr(r.voice)}>{escape(text)}</voice></speak>'
    return await download(
        client,
        "POST",
        r.url + "/cognitiveservices/v1",
        headers={
            "Ocp-Apim-Subscription-Key": key,
            "Content-Type": "application/ssml+xml",
            "X-Microsoft-OutputFormat": "audio-24khz-48kbitrate-mono-mp3",
        },
        content=body.encode(),
    )


async def eleven(client, r, key, text):
    return await download(
        client,
        "POST",
        r.url + "/text-to-speech/" + quote(r.voice, safe=""),
        headers={"xi-api-key": key},
        json={"model_id": r.model, "text": text},
    )


async def minimax(client, r, key, text):
    raw = await download(
        client,
        "POST",
        r.url + "/t2a_v2",
        limit=2 * MAX_AUDIO + 65536,
        headers={"Authorization": "Bearer " + key},
        json={
            "model": r.model,
            "text": text,
            "stream": False,
            "voice_setting": {"voice_id": r.voice},
            "audio_setting": {"format": "mp3"},
        },
    )
    data = json.loads(raw)
    if data.get("base_resp", {}).get("status_code", 0):
        raise ValueError("语音服务拒绝请求，请检查模型、音色和额度")
    return bytes.fromhex(data["data"]["audio"])
