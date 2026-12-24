from typing import Annotated

from pydantic import Field

from feina.config import Record, Store
from feina.contracts.memory import Memory
from feina.kernel import Plugin


class Notes(Record):
    characters: dict[
        Annotated[str, Field(min_length=1, max_length=32)], Annotated[str, Field(max_length=2000)]
    ] = Field(default_factory=dict, max_length=64)


class Notebook:
    def __init__(self, store):
        self.store = store

    def recall(self, character):
        return self.store["memory"].characters.get(character, "")

    def save(self, character, expected, notes):
        if self.recall(character) != expected:
            raise ValueError("笔记已在其他窗口更新，请刷新后重试")
        entries = self.store["memory"].characters.copy()
        if notes:
            entries[character] = notes
        else:
            entries.pop(character, None)
        self.store.replace("memory", {"characters": entries})


class MemoryPlugin(Plugin):
    id = "memory"
    requires = (Store,)
    provides = (Memory,)
    sections = {"memory": Notes}

    async def setup(self, ctx):
        ctx.provide(Memory, Notebook(ctx.require(Store)))
