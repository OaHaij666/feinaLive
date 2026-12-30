import math
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Protocol

from pydantic import Field

from feina.config import Route
from feina.config.catalog import Preset

from . import protocols


class EmbeddingRoute(Route):
    provider: str = "disabled"
    dimensions: int | None = Field(default=None, ge=1, le=8192)


PRESETS = {
    "disabled": Preset("未启用", "none", needs_key=False),
    "openai": Preset("OpenAI", "compatible", "https://api.openai.com/v1", "text-embedding-3-small"),
    "compatible": Preset(
        "OpenAI 兼容", "compatible", "http://127.0.0.1:8000/v1", "local", needs_key=False
    ),
    "gemini": Preset(
        "Google Gemini",
        "gemini",
        "https://generativelanguage.googleapis.com/v1beta",
        "gemini-embedding-2",
    ),
    "ollama": Preset(
        "Ollama", "ollama", "http://127.0.0.1:11434", "nomic-embed-text", needs_key=False
    ),
    "qwen": Preset(
        "通义千问", "qwen", "https://dashscope.aliyuncs.com/compatible-mode/v1", "text-embedding-v4"
    ),
}


@dataclass(frozen=True, slots=True)
class Adapter:
    request: Callable[..., Awaitable[list]]
    batch_size: int = 64


PROTOCOLS = {
    "compatible": Adapter(protocols.compatible),
    "gemini": Adapter(protocols.gemini),
    "ollama": Adapter(protocols.ollama),
    "qwen": Adapter(protocols.compatible, batch_size=10),
}


@dataclass(frozen=True, slots=True)
class Batch:
    space: str
    dimensions: int
    vectors: tuple[tuple[float, ...], ...]


class Embedder(Protocol):
    async def embed(self, texts: tuple[str, ...]) -> Batch: ...


class Embeddings:
    def __init__(self, client, route, catalog):
        self.client = client
        self.route = route
        self.catalog = catalog

    async def embed(self, texts):
        if isinstance(texts, str):
            raise ValueError("请输入文本数组")
        texts = tuple(texts)
        if (
            not 1 <= len(texts) <= 64
            or any(
                not isinstance(text, str) or not text.strip() or len(text) > 16000 for text in texts
            )
            or sum(map(len, texts)) > 100000
        ):
            raise ValueError("请输入 1 至 64 条非空文本，单条最多 16000 字符，总计最多 100000 字符")
        route = self.route().model_copy()
        adapter, key = self.catalog.resolve(route)
        try:
            result = []
            for start in range(0, len(texts), adapter.batch_size):
                batch = texts[start : start + adapter.batch_size]
                vectors = await adapter.request(self.client, route, key, batch)
                if not isinstance(vectors, list) or len(vectors) != len(batch):
                    raise ValueError("向量服务返回的数量与输入不匹配")
                result.extend(vectors)
            if not isinstance(result[0], list):
                raise ValueError("向量服务返回的数据格式无效")
            size = route.dimensions or len(result[0])
            if not 1 <= size <= 8192 or any(
                not isinstance(vector, list) or len(vector) != size for vector in result
            ):
                raise ValueError("向量服务返回的维度不一致")
            if any(
                type(value) not in (int, float) or not math.isfinite(value)
                for vector in result
                for value in vector
            ):
                raise ValueError("向量服务返回了无效数值")
        except (KeyError, TypeError, IndexError, AttributeError, OverflowError) as exc:
            raise ValueError("向量服务返回的数据格式无效") from exc
        space = f"{route.account('embedding')}:{route.model}:{size}"
        return Batch(space, size, tuple(tuple(map(float, vector)) for vector in result))
