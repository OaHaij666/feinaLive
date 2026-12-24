"""Session scheduling and turn limits shared by loop implementations."""

import asyncio
from collections import deque
from dataclasses import dataclass, replace
from uuid import uuid4
from weakref import WeakSet

from feina.contracts.agent import (
    BeforeStep,
    BudgetExceeded,
    Call,
    Exchange,
    Loop,
    OnStopping,
    Prompt,
    Stopping,
    Trace,
)
from feina.kernel import Context


@dataclass
class Job:
    text: str
    result: asyncio.Future[str]


class ActiveTurn:
    def __init__(self, session, job):
        self.owner = session
        self.job = job
        self.input = job.text
        self.step = 0
        self.calls = 0
        self.ids = set()
        self.history = tuple(session.history)
        self.dialogue = []
        self.notes = ()
        self.extra = []
        self.accepting = True

    def checkpoint(self):
        if self.owner.closed or self.job.result.cancelled() or asyncio.current_task().cancelling():
            raise asyncio.CancelledError

    async def prepare(self, exchanges: tuple[Exchange, ...]) -> Prompt:
        self.checkpoint()
        s = self.owner
        if self.step >= s.max_steps:
            raise BudgetExceeded("step limit")
        self.step += 1
        s.record("step")
        additions = (*self.extra, *s.notes)
        self.extra.clear()
        s.notes.clear()
        if exchanges:
            exchanges = (*exchanges[:-1], replace(exchanges[-1], after=additions))
        else:
            self.notes = (*self.notes, *additions)
        prompt = Prompt(
            s.id, s.number, self.step, s.system, self.history, self.input, self.notes, exchanges
        )
        result = await s.ctx.apply(BeforeStep, prompt)
        self.checkpoint()
        return result

    def admit(self, calls: tuple[Call, ...]):
        self.checkpoint()
        if self.calls + len(calls) > self.owner.max_calls or self.step >= self.owner.max_steps:
            raise BudgetExceeded("no budget for batch and follow-up")
        for call in calls:
            if (
                not call.id
                or call.id in self.ids
                or not call.name
                or not isinstance(call.arguments, dict)
            ):
                raise ValueError("invalid or duplicate tool call")
            self.ids.add(call.id)
        self.calls += len(calls)
        self.owner.record("tools")

    async def stopping(self, answer):
        s = self.owner
        result = await s.ctx.apply(OnStopping, Stopping(s.id, s.number, self.step, answer))
        self.checkpoint()
        if result.continuation:
            self.extra.append(result.continuation)
        if not self.extra:
            self.accepting = False
            return True
        self.dialogue.append((self.input, answer))
        self.history = (*self.history, self.dialogue[-1])
        self.input = "\n".join(self.extra)
        self.extra.clear()
        self.notes = ()
        return False


class Conversation:
    def __init__(self, ctx, loop, system, max_steps, max_calls, history_limit):
        self.ctx = ctx
        self.loop = loop
        self.id = uuid4().hex
        self.system = system
        self.max_steps = max_steps
        self.max_calls = max_calls
        self.history = deque(maxlen=history_limit)
        self.entries = deque(maxlen=1024)
        self.notes = []
        self.queue = deque()
        self.number = 0
        self.active = None
        self.task = None
        self._closed = False

    @property
    def closed(self):
        return self._closed or self.ctx.retiring

    @property
    def log(self):
        return tuple(self.entries)

    def record(self, kind):
        self.entries.append(Trace(self.id, self.number, self.active.step, kind))

    def validate(self, text):
        if self.closed:
            raise RuntimeError("session closed")
        if not isinstance(text, str) or not text.strip():
            raise ValueError("expected nonempty input")

    def inject(self, text):
        self.validate(text)
        self.notes.append(text)

    def try_steer(self, text):
        self.validate(text)
        if self.active and self.active.accepting and not self.active.job.result.done():
            self.active.extra.append(text)
            return True
        return False

    def steer(self, text):
        return None if self.try_steer(text) else self.followup(text)

    async def settle(self):
        if self.task:
            await asyncio.gather(self.task, return_exceptions=True)

    def followup(self, text):
        self.validate(text)
        result = asyncio.get_running_loop().create_future()
        self.queue.append(Job(text, result))
        self._start()
        return result

    def _start(self):
        while not self.closed and not self.task and self.queue:
            job = self.queue.popleft()
            if job.result.done():
                continue
            self.number += 1
            turn = self.active = ActiveTurn(self, job)
            self.record("started")
            task = self.task = self.ctx.task(self._run(turn))
            job.result.add_done_callback(self._cancel_waiter)
            task.add_done_callback(self._finished)

    def _cancel_waiter(self, result):
        if (
            result.cancelled()
            and self.active
            and self.active.job.result is result
            and not self.task.cancelling()
        ):
            self.task.cancel()

    async def _run(self, turn):
        try:
            turn.checkpoint()
            answer = await self.loop.run(turn)
            turn.checkpoint()
            if not isinstance(answer, str):
                raise TypeError("loop must return text")
            return answer, None
        except Exception as exc:
            return None, exc
        finally:
            turn.accepting = False

    def _finished(self, task):
        job = self.active.job
        if task.cancelled() or self.closed or job.result.cancelled():
            self.record("cancelled")
            job.result.cancel()
        else:
            answer, error = task.result()
            if error is not None:
                self.record("failed")
                job.result.set_exception(error)
            else:
                self.history.extend(self.active.dialogue)
                self.history.append((self.active.input, answer))
                self.record("completed")
                job.result.set_result(answer)
        self.active = self.task = None
        if self.closed:
            self._discard_queue()
        else:
            self._start()

    def cancel(self):
        if self.active:
            self.active.job.result.cancel()
            if not self.task.cancelling():
                self.task.cancel()

    def _discard_queue(self):
        while self.queue:
            self.queue.popleft().result.cancel()

    async def close(self):
        self._closed = True
        self._discard_queue()
        self.notes.clear()
        self.history.clear()
        self.cancel()
        if self.task:
            await asyncio.gather(self.task, return_exceptions=True)


class Sessions:
    def __init__(self, ctx: Context, loop: Loop):
        self.ctx = ctx
        self.loop = loop
        self.sessions = WeakSet()

    def open(self, *, system="", max_steps=8, max_calls=16, history_limit=12, loop=None):
        if self.ctx.retiring:
            raise RuntimeError("harness retired")
        if (
            any(type(n) is not int or n < 0 for n in (max_steps, max_calls, history_limit))
            or not max_steps
        ):
            raise ValueError("invalid limits")
        session = Conversation(
            self.ctx,
            self.loop if loop is None else loop,
            system,
            max_steps,
            max_calls,
            history_limit,
        )
        self.sessions.add(session)
        return session

    async def close(self):
        for session in list(self.sessions):
            await session.close()
