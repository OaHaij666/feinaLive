import json
from contextlib import aclosing
from dataclasses import asdict

import httpx
from fastapi.responses import StreamingResponse
from pydantic import Field

from feina.config import Record, Route
from feina.studio.rehearsal import prepare
from feina.text import Message, Picture, Reply, ToolResult


class Prompt(Record):
    target: Route | None = None
    text: str = Field(min_length=1, max_length=5000)
    history: list[Message] = Field(default_factory=list, max_length=16)
    picture: Picture | None = None
    output_schema: dict | None = None
    results: list[ToolResult] = Field(default_factory=list, max_length=32)
    tools: list[str] = Field(default_factory=list, max_length=32)


def packet(**data):
    return json.dumps(data, ensure_ascii=False) + "\n"


async def stream_reply(model, request):
    # HTTP status is fixed after the first chunk. Only an explicit done commits a reply.
    try:
        async with aclosing(model.stream(request)) as stream:
            async for event in stream:
                if isinstance(event, Reply):
                    yield packet(
                        done=True,
                        calls=[asdict(c) for c in event.calls],
                        structured=event.structured,
                    )
                    return
                yield packet(delta=event)
        yield packet(error="模型输出流提前结束")
    except httpx.HTTPStatusError as exc:
        yield packet(error=f"模型服务返回 HTTP {exc.response.status_code}，请检查服务配置")
    except (TimeoutError, httpx.TimeoutException):
        yield packet(error="模型请求超时，执行结果未知，请先确认外部状态")
    except httpx.HTTPError:
        yield packet(error="服务连接失败")
    except ValueError as exc:
        yield packet(error=str(exc) if type(exc) is ValueError else "模型返回的数据格式有误")
    except Exception:
        yield packet(error="模型生成失败，请检查服务配置")


def install(app, studio):
    def request(body):
        if body.target is not None:
            saved = studio.settings.store["text"]
            if (body.target.provider, body.target.url, body.target.model) != (
                saved.provider,
                saved.url,
                saved.model,
            ):
                raise ValueError("模型配置已在其他窗口变更，请刷新并确认后再发送")
        return prepare(
            studio.settings.store["profile"],
            body.text,
            body.history,
            body.tools,
            studio.tools if body.tools else None,
            picture=body.picture,
            output_schema=body.output_schema,
            results=tuple(body.results),
            manual_results=True,
        )

    @app.post("/api/generate")
    async def generate(body: Prompt):
        reply = await studio.model.complete(request(body))
        result = {"text": reply.text}
        if body.output_schema:
            result["structured"] = reply.structured
        if body.tools:
            result["calls"] = [asdict(c) for c in reply.calls]
        return result

    @app.post("/api/generate/stream")
    async def stream(body: Prompt):
        return StreamingResponse(
            stream_reply(studio.model, request(body)), media_type="application/x-ndjson"
        )
