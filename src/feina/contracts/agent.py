"""Public ports for independent session, loop and model implementations."""

from asyncio import Future
from dataclasses import dataclass
from typing import Protocol

from feina.kernel import Transform

from .tools import ToolCalls


class BudgetExceeded(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class Call:
    id: str
    name: str
    arguments: dict
    signature: str | None = None


@dataclass(frozen=True, slots=True)
class Answer:
    text: str
    calls: tuple[Call, ...] = ()
    continuation: tuple[str, str] | None = None


@dataclass(frozen=True, slots=True)
class Exchange:
    answer: Answer
    results: tuple[str, ...]
    after: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class Prompt:
    session: str
    turn: int
    step: int
    system: str
    history: tuple[tuple[str, str], ...]
    input: str
    notes: tuple[str, ...]
    exchanges: tuple[Exchange, ...]
    tools: frozenset[str] | None = None
    model_id: str = ""


@dataclass(frozen=True, slots=True)
class Stopping:
    session: str
    turn: int
    step: int
    answer: str
    continuation: str = ""


BeforeStep = Transform(Prompt)
OnStopping = Transform(Stopping)


@dataclass(frozen=True, slots=True)
class Trace:
    session: str
    turn: int
    step: int
    kind: str


class Model(Protocol):
    async def decide(self, prompt: Prompt) -> Answer: ...


class Turn(Protocol):
    input: str

    async def prepare(self, exchanges: tuple[Exchange, ...]) -> Prompt: ...
    async def stopping(self, answer: str) -> bool: ...
    def admit(self, calls: tuple[Call, ...]) -> None: ...
    def checkpoint(self) -> None: ...


class Loop(Protocol):
    async def run(self, turn: Turn) -> str: ...


class LoopBuilder(Protocol):
    def __call__(self, model: Model, tools: ToolCalls) -> Loop: ...


class Session(Protocol):
    id: str

    @property
    def log(self) -> tuple[Trace, ...]: ...
    def followup(self, text: str) -> Future[str]: ...
    def try_steer(self, text: str) -> bool: ...
    async def settle(self) -> None: ...
    def steer(self, text: str) -> Future[str] | None: ...
    def inject(self, text: str) -> None: ...
    def cancel(self) -> None: ...
    async def close(self) -> None: ...


class Harness(Protocol):
    def open(
        self,
        *,
        system: str = "",
        max_steps: int = 8,
        max_calls: int = 16,
        history_limit: int = 12,
        loop: Loop | None = None,
    ) -> Session: ...
