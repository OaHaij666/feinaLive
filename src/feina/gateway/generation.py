import json
from contextlib import aclosing
from dataclasses import asdict

import httpx
from fastapi.responses import StreamingResponse
from pydantic import Field

from feina.config import Record
from feina.studio.rehearsal import prepare
from feina.text import Message, Reply


class Prompt(Record):
    text: str = Field(min_length=1, max_length=5000)
    history: list[Message] = Field(default_factory=list, max_length=16)
    tools: list[str] = Field(default_factory=list, max_length=32)


def packet(**data):
    return json.dumps(data, ensure_ascii=False) + "\n"


async def stream_reply(model, request):
    # HTTP status is fixed after the first chunk. Only an explicit done commits a reply.
    try:
        async with aclosing(model.stream(request)) as stream:
            async for event in stream:
                if isinstance(event, Reply):
                    yield packet(done=True, calls=[asdict(c) for c in event.calls])
                    return
                yield packet(delta=event)
        yield packet(error="模型输出流提前结束")
    except httpx.HTTPStatusError as exc:
        yield packet(error=f"模型服务返回 HTTP {exc.response.status_code}，请检查服务配置")
    except (TimeoutError, httpx.HTTPError):
        yield packet(error="连接失败或请求超时")
    except ValueError as exc:
        yield packet(error=str(exc) if type(exc) is ValueError else "模型返回的数据格式有误")
    except Exception:
        yield packet(error="模型生成失败，请检查服务配置")


def install(app, studio):
    def request(body):
        return prepare(
            studio.settings.store["profile"], body.text, body.history, body.tools, studio.tools
        )

    @app.post("/api/generate")
    async def generate(body: Prompt):
        reply = await studio.model.complete(request(body))
        result = {"text": reply.text}
        if body.tools:
            result["calls"] = [asdict(c) for c in reply.calls]
        return result

    @app.post("/api/generate/stream")
    async def stream(body: Prompt):
        return StreamingResponse(
            stream_reply(studio.model, request(body)), media_type="application/x-ndjson"
        )
