"""Control-plane port. No implementation objects or exception text cross this boundary."""

from typing import Protocol


class Protected(Exception):
    """The web client cannot disable its own recovery channel."""


class Conflict(Exception):
    """A stale edit or an operation that is no longer allowed."""


class Management(Protocol):
    async def snapshot(self) -> dict: ...
    async def change(
        self, name: str, *, revision: str, enabled: bool, implementation: str | None = None
    ) -> dict: ...
    async def repair(self, target: str, *, revision: str) -> dict: ...
