from feina.cognition.actions import Arbiter
from feina.cognition.signals import Pipeline, Reactions, Router
from feina.contracts.activity import Activities
from feina.contracts.cognition import Actions, Attention, Perception, Reflexes
from feina.contracts.tools import ToolCalls
from feina.kernel import Plugin


class ActionPlugin(Plugin):
    id = "actions"
    requires = (ToolCalls,)
    provides = (Actions,)

    async def setup(self, ctx):
        actions = Arbiter(ctx.require(ToolCalls))
        ctx.dispose(actions.close)
        ctx.provide(Actions, actions)


class ReflexPlugin(Plugin):
    id = "reflexes"
    requires = (Actions,)
    provides = (Reflexes,)

    async def setup(self, ctx):
        ctx.provide(Reflexes, Reactions(ctx, ctx.require(Actions)))


class AttentionPlugin(Plugin):
    id = "attention"
    requires = (Activities,)
    provides = (Attention,)

    async def setup(self, ctx):
        ctx.provide(Attention, Router(ctx, ctx.require(Activities)))


class PerceptionPlugin(Plugin):
    id = "perception"
    requires = (Reflexes, Attention)
    provides = (Perception,)

    async def setup(self, ctx):
        ctx.provide(Perception, Pipeline(ctx, ctx.require(Reflexes), ctx.require(Attention)))
