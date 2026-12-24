"""Perception and action ports. Rules contribute candidates without owning the scheduler."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from math import isfinite
from time import monotonic
from typing import Protocol
from uuid import uuid4

from feina.kernel import Transform

from .activity import Mode


@dataclass(frozen=True, slots=True)
class Signal:
    source: str
    kind: str
    text: str
    importance: float = 0.5
    ttl: float = 15
    key: str = ""
    created: float = field(default_factory=monotonic)
    id: str = field(default_factory=lambda: uuid4().hex)
    delivery: Mode | None = None
    scope: str = ""

    def __post_init__(self):
        if not self.source or not self.kind or not self.text.strip() or len(self.text) > 2000:
            raise ValueError("无效信号")
        if not 0 <= self.importance <= 1 or not 0 < self.ttl <= 3600 or not isfinite(self.created):
            raise ValueError("无效信号时效或权重")

    @property
    def expires(self):
        return self.created + self.ttl


@dataclass(frozen=True, slots=True)
class Command:
    resource: str
    name: str
    arguments: dict = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class Reaction:
    key: str
    score: float
    command: Command
    cooldown: float = 0
    suppress: bool = False


@dataclass(frozen=True, slots=True)
class Route:
    target: str
    mode: Mode = Mode.PROACTIVE


@dataclass(frozen=True, slots=True)
class ReflexSelection:
    signal: Signal
    choices: tuple[Reaction, ...] = ()


@dataclass(frozen=True, slots=True)
class Routing:
    signal: Signal
    routes: tuple[Route, ...] = ()


ReflexPlan = Transform(ReflexSelection)
AttentionPlan = Transform(Routing)


class Preempted(RuntimeError):
    pass


class Actions(Protocol):
    async def run(
        self,
        resource: str,
        operation: Callable[[], Awaitable],
        *,
        priority: float = 0,
        interruptible: bool = False,
        shared: bool = False,
        expires: float | None = None,
    ) -> object: ...
    async def invoke(
        self, command: Command, *, priority: float = 0, expires: float | None = None
    ) -> object: ...
    def confirm(self, resource: str) -> None: ...
    def blocked(self) -> tuple[str, ...]: ...


class Reflexes(Protocol):
    async def react(self, signal: Signal) -> bool: ...


class Attention(Protocol):
    async def deliver(self, signal: Signal) -> int: ...


class Perception(Protocol):
    async def publish(self, signal: Signal) -> int: ...
