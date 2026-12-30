"""Bounds on decoded provider responses before protocol parsing."""

import re

import httpx

_NEWLINE = re.compile(rb"[\r\n]")


class ResponseTooLarge(ValueError):
    pass


class LimitedBody(httpx.AsyncByteStream):
    def __init__(self, response, maximum, *, line_bytes=None):
        self.response = response
        self.maximum = maximum
        self.line_bytes = line_bytes

    async def __aiter__(self):
        total = line = 0
        async for chunk in self.response.aiter_bytes():
            total += len(chunk)
            if total > self.maximum:
                raise ResponseTooLarge("服务返回数据超过大小限制")
            if self.line_bytes is not None:
                start = 0
                for boundary in _NEWLINE.finditer(chunk):
                    if line + boundary.start() - start > self.line_bytes:
                        raise ResponseTooLarge("服务返回数据帧超过大小限制")
                    start = boundary.end()
                    line = 0
                line += len(chunk) - start
                if line > self.line_bytes:
                    raise ResponseTooLarge("服务返回数据帧超过大小限制")
            yield chunk


def bounded(response, maximum, *, line_bytes=None):
    # Decoding belongs to the original response. Do not forward Content-Encoding.
    return httpx.Response(
        response.status_code,
        headers={"Content-Type": response.headers.get("Content-Type", "")},
        stream=LimitedBody(response, maximum, line_bytes=line_bytes),
    )
