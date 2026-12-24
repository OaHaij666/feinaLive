import asyncio
from functools import partial
from uuid import uuid4

from . import Registry, Tool


class ComponentTools:
    """Only the current program owner can complete a pending call."""

    def __init__(self, registry, send):
        self.registry = registry
        self.send = send
        self.pending = {}
        self.generation = 0
        self.closed = False

    async def close(self):
        self.closed = True
        try:
            await self.registry.retire("ui")
        finally:
            self.detach()

    def detach(self):
        self.generation += 1
        self.registry.remove("ui")
        for future in self.pending.values():
            if not future.done():
                future.set_exception(ValueError("直播组件已断开"))

    @staticmethod
    def validate(items):
        # Validate declarations even if the registry is temporarily offline.
        Registry.validate((t.name, t.parameters) for t in items)

    def register(self, items):
        if self.closed:
            raise RuntimeError("组件工具已关闭")
        self.registry.replace(
            "ui",
            [
                Tool(
                    t.name, t.description, t.parameters, partial(self.call, self.generation, t.name)
                )
                for t in items
            ],
        )

    async def call(self, generation, name, args):
        if generation != self.generation:
            raise ValueError("直播组件已断开")
        token = uuid4().hex
        future = asyncio.get_running_loop().create_future()
        self.pending[token] = future
        try:
            self.send("invoke", dict(id=token, name=name, args=args))
            return await future
        finally:
            self.pending.pop(token, None)

    def finish(self, token, result, error):
        future = self.pending.get(token)
        if future and not future.done():
            if error:
                future.set_exception(ValueError(error[:150]))
            else:
                future.set_result(result)
