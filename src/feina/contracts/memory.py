"""Small editable per-character memory. Session histories are never persisted here."""

from typing import Protocol


class Memory(Protocol):
    def recall(self, character: str) -> str: ...
    def save(self, character: str, expected: str, notes: str) -> None: ...
