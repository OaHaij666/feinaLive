"""Declarations are copied at registration. Services are keyed by contract type."""

from abc import ABC, abstractmethod
from dataclasses import dataclass
from enum import StrEnum
from graphlib import CycleError, TopologicalSorter
from typing import ClassVar

from .context import Context


class Plugin(ABC):
    id: ClassVar[str]
    requires: ClassVar[tuple[type, ...]] = ()
    provides: ClassVar[tuple[type, ...]] = ()

    @abstractmethod
    async def setup(self, ctx: Context) -> None: ...


class State(StrEnum):
    WAITING = "waiting"
    STARTING = "starting"
    ACTIVE = "active"
    STOPPING = "stopping"
    DISABLED = "disabled"
    FAILED = "failed"


@dataclass(frozen=True, slots=True)
class Status:
    id: str
    state: State
    missing: tuple[type, ...]
    error: str | None
    blocked: bool = False


@dataclass(frozen=True, slots=True)
class Definition:
    id: str
    factory: type[Plugin]
    requires: tuple[type, ...]
    provides: tuple[type, ...]

    @classmethod
    def read(cls, plugin: type[Plugin]):
        if not isinstance(plugin, type) or not issubclass(plugin, Plugin):
            raise TypeError("load expects a Plugin class")
        name = getattr(plugin, "id", None)
        if not isinstance(name, str) or not name.strip() or name != name.strip():
            raise ValueError("plugin id must be a non-empty trimmed string")
        for keys in (plugin.requires, plugin.provides):
            if not isinstance(keys, tuple) or not all(isinstance(k, type) for k in keys):
                raise TypeError(f"{name}: use a tuple of service types")
            if len(keys) != len(set(keys)):
                raise ValueError(f"{name}: duplicate service declaration")
        return cls(name, plugin, plugin.requires, plugin.provides)


def dependency_order(definitions: list[Definition]) -> tuple[str, ...]:
    """Validate even disabled definitions. Missing services are resolved on later loads."""
    owners: dict[type, str] = {}
    for definition in definitions:
        for key in definition.provides:
            if key in owners:
                raise ValueError(f"{key.__name__} provided by {owners[key]} and {definition.id}")
            owners[key] = definition.id
    graph = TopologicalSorter()
    for definition in definitions:
        graph.add(definition.id, *(owners[k] for k in definition.requires if k in owners))
    try:
        return tuple(graph.static_order())
    except CycleError as exc:
        raise ValueError("plugin cycle: " + " -> ".join(exc.args[1])) from exc
