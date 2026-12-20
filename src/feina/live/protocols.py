from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from . import Message


EventSink = Callable[["Message"], bool]
StatusSink = Callable[[str], None]


class Connector(Protocol):
    """Connect one room and emit normalized events until cancelled."""

    async def __call__(self, room: str, emit: EventSink, status: StatusSink) -> None: ...


ConnectorMap = Mapping[str, Connector]


class EventSource(Protocol):
    """The small surface an application flow needs from a live session."""

    def state(self) -> dict: ...

    def accept(self, session: str, event: Message) -> bool: ...

    async def switch(self, room=None, *, expected: str | None = None) -> dict | None: ...

    async def close(self) -> None: ...
