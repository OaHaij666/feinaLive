"""Local execution policy. Never persist tool arguments, results or provider errors."""

import asyncio
from collections import Counter, deque
from datetime import datetime
from time import monotonic
from typing import Literal

from pydantic import Field

from feina.config import Record


class Rule(Record):
    access: Literal["enabled", "manual", "disabled"] = "enabled"
    parallel: int = Field(default=1, ge=1, le=16)
    seconds: float = Field(default=20, ge=0.1, le=120)


class Rules(Record):
    limit: int = Field(default=8, ge=1, le=64)
    overrides: dict[str, Rule] = Field(default_factory=dict, max_length=512)

    def get(self, name):
        return self.overrides.get(name, Rule())


class ToolDenied(PermissionError):
    """A tool guard explicitly rejected this request."""


class UnknownOutcome(TimeoutError):
    """A dispatched operation may already have had an external effect."""


class Execution:
    cancellation_grace = 0.5

    def __init__(self, settings):
        self.settings = settings
        self.active = Counter()
        self.running = {}
        self.recent = deque(maxlen=100)

    def _finished(self, task):
        _, name, _ = self.running.pop(task)
        self.active[name] -= 1
        if not self.active[name]:
            del self.active[name]
        if not task.cancelled():
            task.exception()  # Observe late failures without logging arguments or results.

    async def drain(self, groups=None):
        deadlines = {
            task: deadline
            for task, (group, _, deadline) in self.running.items()
            if groups is None or group in groups
        }
        if deadlines:
            timeout = max(0, max(deadlines.values()) - monotonic()) + self.cancellation_grace
            _, pending = await asyncio.wait(deadlines, timeout=timeout)
            if pending:
                raise RuntimeError("工具仍有未退出的调用")

    async def run(self, name, resolve, args, manual, *, before_call=None):
        start = monotonic()
        outcome = "rejected"
        try:
            policy = self.settings()
            rule = policy.get(name)
            if rule.access == "disabled" or (rule.access == "manual" and not manual):
                raise ValueError("该工具的权限不允许本次调用")
            group, tool = resolve(name, args)
            if self.active.total() >= policy.limit or self.active[name] >= rule.parallel:
                outcome = "busy"
                raise ValueError("工具繁忙，请稍后再试")
            if before_call is not None:
                before_call()
            outcome = "failed"
            task = asyncio.ensure_future(tool.run(args))
            self.active[name] += 1
            self.running[task] = (group, name, monotonic() + rule.seconds)
            task.add_done_callback(self._finished)
            try:
                done, _ = await asyncio.wait([task], timeout=rule.seconds)
                if not done:
                    raise TimeoutError
                result = task.result()
            except (asyncio.CancelledError, TimeoutError):
                task.cancel()
                # Give cooperative workers a turn, but never let a provider suppress a deadline.
                if not task.done():
                    await asyncio.wait([task], timeout=0)
                raise
            outcome = "ok"
            return result
        except TimeoutError as exc:
            outcome = "timeout"
            raise UnknownOutcome("工具调用超时，执行结果未知，请先确认外部状态") from exc
        except asyncio.CancelledError:
            outcome = "cancelled"
            raise
        finally:
            self.recent.appendleft(
                dict(
                    name=name[:160],
                    time=datetime.now().astimezone().isoformat(timespec="seconds"),
                    duration_ms=round((monotonic() - start) * 1000),
                    status=outcome,
                )
            )
