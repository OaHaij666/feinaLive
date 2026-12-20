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


class Execution:
    def __init__(self, settings):
        self.settings = settings
        self.active = Counter()
        self.recent = deque(maxlen=100)

    async def run(self, name, resolve, args, manual):
        start = monotonic()
        outcome = "rejected"
        admitted = False
        try:
            policy = self.settings()
            rule = policy.get(name)
            if rule.access == "disabled" or (rule.access == "manual" and not manual):
                raise ValueError("该工具的权限不允许本次调用")
            tool = resolve(name, args)
            if self.active.total() >= policy.limit or self.active[name] >= rule.parallel:
                outcome = "busy"
                raise ValueError("工具繁忙，请稍后再试")
            self.active[name] += 1
            admitted = True
            outcome = "failed"
            async with asyncio.timeout(rule.seconds):
                result = await tool.run(args)
            outcome = "ok"
            return result
        except TimeoutError:
            outcome = "timeout"
            raise
        except asyncio.CancelledError:
            outcome = "cancelled"
            raise
        finally:
            if admitted:
                self.active[name] -= 1
                if not self.active[name]:
                    del self.active[name]
            self.recent.appendleft(
                dict(
                    name=name[:160],
                    time=datetime.now().astimezone().isoformat(timespec="seconds"),
                    duration_ms=round((monotonic() - start) * 1000),
                    status=outcome,
                )
            )
