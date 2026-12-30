from contextlib import aclosing

from feina.transport import ResponseTooLarge, bounded

MAX_AUDIO = 32 * 1024 * 1024


async def packet_lines(response):
    source = bounded(response, 2 * MAX_AUDIO, line_bytes=2 * 1024 * 1024)
    try:
        async for line in source.aiter_lines():
            yield line
    except ResponseTooLarge as exc:
        raise ValueError(str(exc)) from exc


async def read_bytes(response, limit=MAX_AUDIO):
    response.raise_for_status()
    length = response.headers.get("content-length", "")
    if length.isdecimal() and int(length) > limit:
        raise ValueError("语音响应过大")
    data = bytearray()
    async for chunk in response.aiter_bytes(chunk_size=65536):
        if len(data) + len(chunk) > limit:
            raise ValueError("语音响应过大")
        data.extend(chunk)
    return bytes(data)


async def download(client, method, url, *, limit=MAX_AUDIO, **options):
    async with client.stream(method, url, follow_redirects=False, **options) as response:
        return await read_bytes(response, limit)


async def collect(source):
    data = bytearray()
    async with aclosing(source):
        async for chunk in source:
            if len(data) + len(chunk.data) > MAX_AUDIO:
                raise ValueError("语音响应过大")
            data.extend(chunk.data)
    return bytes(data)
