import logging
from collections import OrderedDict
from time import monotonic

from feina.contracts.activity import Notice
from feina.contracts.cognition import AttentionPlan, ReflexPlan, ReflexSelection, Routing


class Reactions:
    def __init__(self, ctx, actions):
        self.ctx = ctx
        self.actions = actions
        self.cooldowns = {}
        self.active = set()

    async def react(self, signal):
        plan = await self.ctx.apply(ReflexPlan, ReflexSelection(signal))
        now = monotonic()
        self.cooldowns = {k: v for k, v in self.cooldowns.items() if v > now}
        choices = (
            r
            for r in plan.choices
            if r.score > 0 and r.key not in self.cooldowns and r.key not in self.active
        )
        winner = max(choices, key=lambda r: r.score, default=None)
        if not winner or signal.expires <= now:
            return False
        self.active.add(winner.key)
        try:
            await self.actions.invoke(winner.command, priority=winner.score, expires=signal.expires)
            self.cooldowns[winner.key] = monotonic() + winner.cooldown
            return winner.suppress
        finally:
            self.active.remove(winner.key)


class Router:
    def __init__(self, ctx, activities):
        self.ctx = ctx
        self.activities = activities

    async def deliver(self, signal):
        plan = await self.ctx.apply(AttentionPlan, Routing(signal))
        count = 0
        targets = set()
        for route in plan.routes:
            if route.target in targets:
                continue
            targets.add(route.target)
            message = Notice(
                signal.text,
                route.mode,
                signal.source,
                signal.key,
                signal.ttl,
                signal.importance,
                signal.created,
                payload=signal,
            )
            count += self.activities.send(route.target, message)
        return count


class Pipeline:
    def __init__(self, ctx, reflexes, attention):
        self.ctx = ctx
        self.reflexes = reflexes
        self.attention = attention
        self.seen = OrderedDict()

    async def publish(self, signal):
        key = (signal.scope, signal.source, signal.id)
        if self.ctx.retiring or signal.expires <= monotonic() or key in self.seen:
            return 0
        self.seen[key] = None
        if len(self.seen) > 2048:
            self.seen.popitem(last=False)
        try:
            if await self.reflexes.react(signal):
                return 0
        except Exception as exc:
            logging.getLogger(__name__).warning("reflex_failed %s", type(exc).__name__)
        if self.ctx.retiring or signal.expires <= monotonic():
            return 0
        return await self.attention.deliver(signal)
