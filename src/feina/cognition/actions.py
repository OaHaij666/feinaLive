"""Priority within a resource. A dispatched tool retains its lease until it settles."""

import asyncio
from dataclasses import dataclass
from time import monotonic

from feina.contracts.cognition import Command, Preempted
from feina.contracts.tools import ToolCalls


@dataclass(eq=False)
class Claim:
    priority: float
    interruptible: bool
    shared: bool
    worker: asyncio.Task | None = None
    preempted: bool = False


class Lane:
    def __init__(self):
        self.queue = []
        self.owners = set()
        self.changed = asyncio.Event()
        self.unknown = False

    async def acquire(self, claim, expires):
        self.queue.append(claim)
        try:
            while True:
                self.changed.clear()
                if self.unknown:
                    raise RuntimeError("上次操作结果未知，请先确认外部状态")
                if expires is not None and expires <= monotonic():
                    raise Preempted("动作已过期")
                if max(self.queue, key=lambda c: c.priority) is claim:
                    conflicts = [o for o in self.owners if not (claim.shared and o.shared)]
                    if not conflicts:
                        self.owners.add(claim)
                        return
                    for owner in conflicts:
                        if (
                            owner.interruptible
                            and not owner.preempted
                            and owner.priority < claim.priority
                        ):
                            owner.preempted = True
                            owner.worker.cancel()
                try:
                    async with asyncio.timeout(None if expires is None else expires - monotonic()):
                        await self.changed.wait()
                except TimeoutError as exc:
                    raise Preempted("动作已过期") from exc
        finally:
            self.queue.remove(claim)
            self.changed.set()


class Arbiter:
    def __init__(self, tools: ToolCalls):
        self.tools = tools
        self.lanes = {}
        self.closed = False

    def blocked(self):
        return tuple(k for k, lane in self.lanes.items() if lane.unknown)

    def confirm(self, resource):
        lane = self.lanes.get(resource)
        if lane is None or not lane.unknown or lane.owners:
            raise ValueError("资源无需确认或仍在使用")
        lane.unknown = False

    async def invoke(self, command: Command, *, priority=0, expires=None):
        return await self.run(
            command.resource,
            lambda: self.tools.invoke(command.name, command.arguments, manual=False),
            priority=priority,
            expires=expires,
        )

    async def run(
        self, resource, operation, *, priority=0, interruptible=False, shared=False, expires=None
    ):
        if self.closed:
            raise RuntimeError("action service closed")
        lane = self.lanes.setdefault(resource, Lane())
        claim = Claim(priority, interruptible, shared)
        await lane.acquire(claim, expires)
        try:
            if self.closed:
                raise RuntimeError("action service closed")
            worker = claim.worker = asyncio.create_task(operation())
            cancelled = False
            while not worker.done():
                try:
                    await asyncio.shield(worker)
                except asyncio.CancelledError:
                    if asyncio.current_task().cancelling():
                        cancelled = True
                        if interruptible:
                            worker.cancel()
                except Exception:
                    break
            if worker.cancelled():
                if claim.preempted and not cancelled:
                    raise Preempted(resource)
                if not interruptible and not shared:
                    lane.unknown = True
                raise asyncio.CancelledError
            error = worker.exception()
            if isinstance(error, TimeoutError) and not shared:
                lane.unknown = True
            if cancelled:
                raise asyncio.CancelledError
            if claim.preempted:
                raise Preempted(resource)
            return worker.result()
        finally:
            lane.owners.discard(claim)
            lane.changed.set()

    async def close(self):
        self.closed = True
        for lane in self.lanes.values():
            for owner in lane.owners:
                if owner.interruptible:
                    owner.worker.cancel()
            while lane.owners:
                lane.changed.clear()
                await lane.changed.wait()
