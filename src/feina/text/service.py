from collections.abc import AsyncIterator
from contextlib import aclosing

from httpx_sse import EventSource, SSEError

from feina.transport import ResponseTooLarge, bounded

from .chat import Chat
from .contracts import Message, Reply, Request
from .deepseek import DeepSeek
from .gemini import Gemini
from .messages import Messages
from .providers import generation_model

PROTOCOLS = {"chat": Chat, "deepseek": DeepSeek, "messages": Messages, "gemini": Gemini}


_DONE = object()
MAX_RESPONSE = 8 * 1024 * 1024
MAX_LINE = 512 * 1024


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
        generation_model(route.model)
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
        if adapter is not DeepSeek and any(
            batch.continuation for batch in request.feedback_batches
        ):
            raise ValueError("模型路由已变化，请重新开始这一轮")
        turn = adapter(request)
        url, headers, body = turn.encode(route, key, stream)
        if stream:
            headers["Accept"] = "text/event-stream"
        async with self.client.stream("POST", url, headers=headers, json=body) as res:
            res.raise_for_status()
            is_stream = (
                stream and "text/event-stream" in res.headers.get("content-type", "").lower()
            )
            terminated = False
            async for item in packets(res, is_stream):
                if item is _DONE:
                    terminated = True
                    break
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
        if is_stream:
            turn.end_stream(route, terminated)
        yield turn.finish(is_stream)


async def packets(response, stream):
    response = bounded(response, MAX_RESPONSE, line_bytes=MAX_LINE if stream else None)
    try:
        if not stream:
            await response.aread()
            yield response.json()
            return
        async with aclosing(EventSource(response).aiter_sse()) as events:
            async for event in events:
                if event.event == "error":
                    raise ValueError
                if event.data.strip() == "[DONE]":
                    yield _DONE
                    return
                if event.data:
                    yield event.json()
    except ResponseTooLarge as exc:
        raise ValueError(str(exc)) from exc
    except (SSEError, ValueError) as exc:
        raise ValueError("无法解析模型响应，请确认服务协议") from exc
