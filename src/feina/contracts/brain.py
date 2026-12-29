"""Values used at the boundary between independent activity providers."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

from .activity import Program


@dataclass(frozen=True, slots=True)
class Address:
    run: str
    slot: str
    instance: str

    def __str__(self):
        return f"{self.run}/{self.slot}/{self.instance}"


@dataclass(frozen=True, slots=True)
class Envelope:
    id: str
    target: str
    sender: str
    kind: str
    body: dict
    trace: str
    cause: str
    hop: int
    expires: float


@dataclass(frozen=True, slots=True)
class ActorPorts:
    """One instance's capabilities. Optional operations depend on its role."""

    address: str
    slot: str
    kind: str
    task: dict | None
    discover: Callable
    ask: Callable
    decide: Callable
    delegate: Callable | None = None
    result: Callable | None = None
    complete: Callable | None = None
    wake: Callable | None = None
    send: Callable | None = None
    propose: Callable | None = None
    review: Callable | None = None
    approve: Callable | None = None
    activate: Callable | None = None
    speak: Callable | None = None
    report: Callable | None = None


@dataclass(frozen=True, slots=True)
class Provider:
    name: str
    kind: str
    create: Callable[[ActorPorts], Program]
    capabilities: tuple[str, ...] = ()


class ActivityFactories(Protocol):
    def register(self, provider: Provider) -> Callable: ...
    def resolve(self, name: str) -> Provider: ...
    def contribute(self, name: str, component: object) -> Callable: ...
