"""One task per running activity. Each admission gets a fresh program."""

import asyncio
from time import monotonic

from feina.contracts.activity import Activity, Mode, Next, Notice, State, View
from feina.kernel import Context


class Slot:
    capacity = 32

    def __init__(self, spec: Activity, ctx: Context):
        self.spec = spec
        self.ctx = ctx
        self.state = State.STOPPED
        self.steps = self.dropped = 0
        self.error = None
        self.program = None
        self.task = None
        self.busy = False
        self.pending: list[Notice] = []
        self.wake = asyncio.Event()
        self.deadline = None
        self.retiring = False

    def view(self):
        return View(
            self.spec.name,
            self.state,
            self.steps,
            sum(not n.expired for n in self.pending),
            self.busy,
            self.error,
            self.dropped,
        )

    def prune(self):
        before = len(self.pending)
        self.pending = [n for n in self.pending if not n.expired]
        self.dropped += before - len(self.pending)

    def send(self, message: Notice):
        if self.retiring or self.state not in (State.RUNNING, State.PAUSED) or message.expired:
            return False
        if message.mode is Mode.SILENT:
            return True
        if message.mode is Mode.STEER and self.busy and self.state is State.RUNNING:
            steer = getattr(self.program, "steer", None)
            if steer and steer(message):
                return True
        self.prune()
        if message.key:
            self.pending = [
                n for n in self.pending if (n.source, n.key) != (message.source, message.key)
            ]
        if len(self.pending) >= self.capacity:
            victim = min(self.pending, key=lambda n: n.priority)
            self.dropped += 1
            if message.priority < victim.priority:
                return False
            self.pending.remove(victim)
        self.pending.append(message)
        if message.mode is not Mode.PASSIVE:
            self.wake.set()
        return True

    def begin(self, program):
        self.program = program
        self.steps = self.dropped = 0
        self.error = None
        self.pending.clear()
        self.deadline = monotonic() if self.spec.immediate else None
        self.run()

    def run(self):
        self.state = State.RUNNING
        self.task = self.ctx.task(self._drive())

    async def _drive(self):
        try:
            while self.state is State.RUNNING and not self.ctx.retiring:
                self.wake.clear()
                self.prune()
                if not any(n.mode is not Mode.PASSIVE for n in self.pending):
                    wait = None if self.deadline is None else self.deadline - monotonic()
                    if wait is None or wait > 0:
                        try:
                            async with asyncio.timeout(wait):
                                await self.wake.wait()
                        except TimeoutError:
                            pass
                        continue
                batch, self.pending = tuple(self.pending), []
                self.busy = True
                try:
                    plan = await self.program.step(batch)
                finally:
                    self.busy = False
                if self.state is not State.RUNNING or self.ctx.retiring:
                    return
                if not isinstance(plan, Next):
                    raise TypeError("activity must return Next")
                self.steps += 1
                if plan.done:
                    await self.release()
                    self.state = State.FINISHED
                    return
                self.deadline = None if plan.delay is None else monotonic() + plan.delay
                await asyncio.sleep(0)
        except asyncio.CancelledError:
            if self.state is State.RUNNING and not self.ctx.retiring:
                await self.fail("CancelledError")
            raise
        except Exception as exc:
            await self.fail(type(exc).__name__)

    async def fail(self, error):
        self.error = error
        try:
            await self.release()
        except Exception as exc:
            self.error = type(exc).__name__
        self.state = State.FAILED

    async def release(self):
        self.pending.clear()
        if self.program is not None:
            await self.program.close()
            self.program = None

    async def suspend(self):
        if self.state is not State.RUNNING:
            raise ValueError("活动未运行")
        self.state = State.PAUSED
        if self.busy:
            self.deadline = monotonic()
        if self.task and not self.task.done():
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)

    async def stop(self):
        if self.state is State.RUNNING:
            await self.suspend()
        await self.release()
        self.state = State.STOPPED
        self.error = None


class Scheduler:
    def __init__(self, ctx: Context):
        self.ctx = ctx
        self.slots: dict[str, Slot] = {}
        self.lock = asyncio.Lock()

    def check(self):
        if self.ctx.retiring:
            raise RuntimeError("activity service closed")

    def register(self, activity: Activity):
        self.check()
        name = activity.name
        if not name.strip() or name in self.slots:
            raise ValueError("无效或重复的活动")
        slot = self.slots[name] = Slot(activity, self.ctx)

        async def remove():
            slot.retiring = True
            async with self.lock:
                if self.slots.get(name) is slot:
                    await slot.stop()
                    del self.slots[name]

        return remove

    def current(self, name):
        self.check()
        slot = self.slots.get(name)
        if slot is None or slot.retiring:
            raise ValueError("未注册活动")
        return slot

    def view(self, name):
        return self.current(name).view()

    def send(self, name, message):
        slot = self.slots.get(name)
        return bool(slot and not self.ctx.retiring and slot.send(message))

    async def start(self, name):
        async with self.lock:
            slot = self.current(name)
            if slot.program is not None:
                raise ValueError("活动已经启动")
            slot.begin(slot.spec.create())

    async def pause(self, name):
        async with self.lock:
            await self.current(name).suspend()

    async def resume(self, name):
        async with self.lock:
            slot = self.current(name)
            if slot.state is not State.PAUSED:
                raise ValueError("活动未暂停")
            slot.run()

    async def stop(self, name):
        async with self.lock:
            await self.current(name).stop()

    async def switch(self, old, new):
        async with self.lock:
            source, target = self.current(old), self.current(new)
            if source.state is not State.RUNNING or target.state not in (
                State.STOPPED,
                State.FINISHED,
                State.PAUSED,
            ):
                raise ValueError("无法切换活动")
            staged = None if target.state is State.PAUSED else target.spec.create()
            try:
                await source.suspend()
                self.current(new)
                if staged is None:
                    target.run()
                else:
                    target.begin(staged)
            except BaseException:
                if staged is not None:
                    await staged.close()
                if source.state is State.PAUSED and not self.ctx.retiring:
                    source.run()
                raise

    async def close(self):
        async with self.lock:
            for slot in self.slots.values():
                await slot.stop()
            self.slots.clear()
