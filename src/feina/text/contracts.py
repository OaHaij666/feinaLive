"""Public text-generation contracts. One request produces at most one assistant turn."""

from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Literal, Protocol

from pydantic import Field

from feina.config import Record

from .features import Picture, ToolResult, check_schema


class Message(Record):
    role: Literal["user", "assistant"]
    text: str = Field(min_length=1, max_length=16000)


@dataclass(frozen=True)
class Function:
    name: str
    description: str
    parameters: dict


@dataclass(frozen=True)
class ToolBatch:
    results: tuple[ToolResult, ...]
    text: str = ""
    after: str = ""
    continuation: tuple[str, str] | None = None


@dataclass(frozen=True)
class Request:
    messages: tuple[Message, ...]
    system: str = ""
    tools: tuple[Function, ...] = ()

    picture: Picture | None = None
    output_schema: dict | None = None
    results: tuple[ToolResult, ...] = ()

    batches: tuple[ToolBatch, ...] = ()
    model_id: str = ""
    manual_results: bool = False

    @property
    def feedback_batches(self):
        return (*self.batches, ToolBatch(self.results)) if self.results else self.batches

    def __post_init__(self):
        check_schema(self.output_schema)
        if any(not batch.results for batch in self.batches):
            raise ValueError("工具批次不能为空")
        ids = [r.id for batch in self.feedback_batches for r in batch.results]
        if len(set(ids)) != len(ids):
            raise ValueError("工具结果标识重复")
        if not self.messages or self.messages[-1].role != "user":
            raise ValueError("最后一条消息须来自用户")
        if len({fn.name for fn in self.tools}) != len(self.tools):
            raise ValueError("请勿重复声明工具")


@dataclass(frozen=True)
class Proposal:
    id: str
    name: str
    arguments: dict
    signature: str | None = None


@dataclass(frozen=True)
class Reply:
    text: str
    calls: tuple[Proposal, ...] = ()
    structured: dict | None = None
    continuation: tuple[str, str] | None = None


class Generator(Protocol):
    async def generate(self, prompt: str, system: str) -> str: ...
    async def complete(self, request: Request) -> Reply: ...
    def stream(self, request: Request) -> AsyncIterator[str | Reply]: ...
