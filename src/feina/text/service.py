from collections.abc import AsyncIterator
from contextlib import aclosing

from httpx_sse import EventSource, SSEError

from .chat import Chat
from .contracts import Message, Reply, Request
from .gemini import Gemini
from .messages import Messages

PROTOCOLS = {"chat": Chat, "messages": Messages, "gemini": Gemini}


class Generation:
    def __init__(self, client, route, catalog):
        self.client = client
        self.route = route
        self.catalog = catalog

    async def generate(self, prompt, system=""):
        answer = await self.complete(Request((Message(role="user", text=prompt),), system))
        return answer.text

    async def complete(self, request: Request) -> Reply:
        async with aclosing(self._run(request, False, self.route())) as events:
            async for event in events:
                if isinstance(event, Reply):
                    return event
        raise ValueError("服务未返回结果")

    def stream(self, request: Request) -> AsyncIterator[str | Reply]:
        # Streaming responses may start iterating after another window changes settings.
        return self._run(request, True, self.route())

    async def _run(self, request, stream, route):
        if route.provider == "disabled":
            raise ValueError("请先选择文本模型")
        if request.model_id:
            route = route.model_copy(update={"model": request.model_id})
        required = {
            "stream": stream,
            "tools": request.tools or request.feedback_batches,
            "vision": request.picture,
            "structured": request.output_schema,
        }
        for feature in route.disabled_features:
            if required[feature]:
                raise ValueError(f"当前模型已禁用该能力（{feature}）")
        adapter, key = self.catalog.resolve(route)
        turn = adapter(request)
        url, headers, body = turn.encode(route, key, stream)
        if stream:
            headers["Accept"] = "text/event-stream"
        async with self.client.stream("POST", url, headers=headers, json=body) as res:
            res.raise_for_status()
            is_stream = (
                stream and "text/event-stream" in res.headers.get("content-type", "").lower()
            )
            async for item in packets(res, is_stream):
                if not isinstance(item, dict) or "error" in item:
                    raise ValueError("模型服务返回错误")
                try:
                    chunk = turn.decode(item, is_stream)
                    if not isinstance(chunk, str):
                        raise TypeError
                except (TypeError, KeyError, AttributeError, IndexError) as exc:
                    raise ValueError("模型返回的数据格式与所选协议不符") from exc
                if chunk:
                    turn.parts.append(chunk)
                    if stream:
                        yield chunk
        yield turn.finish(is_stream)


async def packets(response, stream):
    try:
        if not stream:
            await response.aread()
            yield response.json()
            return
        async for event in EventSource(response).aiter_sse():
            if event.event == "error":
                raise ValueError
            if event.data.strip() == "[DONE]":
                break
            if event.data:
                yield event.json()
    except (SSEError, ValueError) as exc:
        raise ValueError("无法解析模型响应，请确认服务协议") from exc
