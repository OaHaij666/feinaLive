"""An activity may own a session, an ordinary coroutine, or another local program."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from enum import StrEnum
from math import isfinite
from time import monotonic
from typing import Protocol


class State(StrEnum):
    STOPPED = "stopped"
    RUNNING = "running"
    PAUSED = "paused"
    FINISHED = "finished"
    FAILED = "failed"


class Mode(StrEnum):
    PROACTIVE = "proactive"
    PASSIVE = "passive"
    STEER = "steer"
    SILENT = "silent"


@dataclass(frozen=True, slots=True)
class Notice:
    text: str
    mode: Mode = Mode.PROACTIVE
    source: str = "operator"
    key: str = ""
    ttl: float = 30
    priority: float = 0.5
    created: float = field(default_factory=monotonic)
    payload: object | None = None

    def __post_init__(self):
        if not self.text.strip() or len(self.text) > 2000 or not isinstance(self.mode, Mode):
            raise ValueError("无效活动消息")
        if not 0 <= self.priority <= 1 or not 0 < self.ttl <= 3600 or not isfinite(self.created):
            raise ValueError("无效消息时效或权重")

    @property
    def expired(self):
        return monotonic() >= self.created + self.ttl


@dataclass(frozen=True, slots=True)
class Next:
    delay: float | None = None
    done: bool = False

    def __post_init__(self):
        if self.delay is not None and (self.done or not isfinite(self.delay) or self.delay < 0):
            raise ValueError("无效唤醒时间")

    @classmethod
    def wait(cls):
        return cls()

    @classmethod
    def after(cls, seconds: float):
        return cls(seconds)

    @classmethod
    def finish(cls):
        return cls(done=True)


class Program(Protocol):
    async def step(self, mail: tuple[Notice, ...]) -> Next: ...
    async def close(self) -> None: ...


@dataclass(frozen=True, slots=True)
class Activity:
    name: str
    create: Callable[[], Program]
    immediate: bool = True


@dataclass(frozen=True, slots=True)
class View:
    name: str
    state: State
    steps: int
    pending: int
    busy: bool
    error: str | None
    dropped: int


class Activities(Protocol):
    def register(self, activity: Activity) -> Callable[[], Awaitable[None]]: ...
    def view(self, name: str) -> View: ...
    def send(self, name: str, message: Notice) -> bool: ...
    async def start(self, name: str) -> None: ...
    async def pause(self, name: str) -> None: ...
    async def resume(self, name: str) -> None: ...
    async def stop(self, name: str) -> None: ...
    async def switch(self, old: str, new: str) -> None: ...
