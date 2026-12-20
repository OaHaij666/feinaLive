from urllib.parse import quote
from xml.sax.saxutils import escape, quoteattr


async def openai(client, r, key, text):
    res = await client.post(
        r.url + "/audio/speech",
        headers={"Authorization": "Bearer " + key} if key else {},
        json=dict(model=r.model, input=text, voice=r.voice, response_format="mp3"),
    )
    return res.raise_for_status().content


async def azure(client, r, key, text):
    body = f'<speak version="1.0" xmlns="http://www.w3.org/2001/10/synthesis" xml:lang="zh-CN"><voice name={quoteattr(r.voice)}>{escape(text)}</voice></speak>'
    res = await client.post(
        r.url + "/cognitiveservices/v1",
        headers={
            "Ocp-Apim-Subscription-Key": key,
            "Content-Type": "application/ssml+xml",
            "X-Microsoft-OutputFormat": "audio-24khz-48kbitrate-mono-mp3",
        },
        content=body.encode(),
    )
    return res.raise_for_status().content


async def eleven(client, r, key, text):
    res = await client.post(
        r.url + "/text-to-speech/" + quote(r.voice, safe=""),
        headers={"xi-api-key": key},
        json={"model_id": r.model, "text": text},
    )
    return res.raise_for_status().content


async def minimax(client, r, key, text):
    res = await client.post(
        r.url + "/t2a_v2",
        headers={"Authorization": "Bearer " + key},
        json={
            "model": r.model,
            "text": text,
            "stream": False,
            "voice_setting": {"voice_id": r.voice},
            "audio_setting": {"format": "mp3"},
        },
    )
    data = res.raise_for_status().json()
    if data.get("base_resp", {}).get("status_code", 0):
        raise ValueError("语音服务拒绝请求，请检查模型、音色和额度")
    return bytes.fromhex(data["data"]["audio"])
