"""Tool extension points carry no arguments, return values or exception messages."""

from dataclasses import dataclass
from typing import Protocol

from feina.kernel import Guard


@dataclass(frozen=True, slots=True)
class ToolRequest:
    name: str
    manual: bool


BeforeToolExecution = Guard(ToolRequest)


class ToolCalls(Protocol):
    """Callers can request execution without receiving registration rights."""

    async def invoke(self, name: str, args: dict, *, manual: bool = False) -> object: ...


@dataclass(frozen=True, slots=True)
class ToolExecuted:
    """One successful invocation, after the tool registry has returned."""

    name: str
