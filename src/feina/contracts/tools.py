"""Tool extension points carry no arguments, return values or exception messages."""

from dataclasses import dataclass

from feina.kernel import Guard


@dataclass(frozen=True, slots=True)
class ToolRequest:
    name: str
    manual: bool


BeforeToolExecution = Guard(ToolRequest)


@dataclass(frozen=True, slots=True)
class ToolExecuted:
    """One successful invocation, after the tool registry has returned."""

    name: str
