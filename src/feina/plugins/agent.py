from feina.agent.loop import DefaultLoop
from feina.agent.runtime import Sessions
from feina.contracts.agent import Harness, Loop, LoopBuilder, Model
from feina.contracts.tools import ToolCalls
from feina.kernel import Plugin


class HarnessPlugin(Plugin):
    id = "agent-harness"
    requires = (Loop,)
    provides = (Harness,)

    async def setup(self, ctx):
        sessions = Sessions(ctx, ctx.require(Loop))
        ctx.dispose(sessions.close)
        ctx.provide(Harness, sessions)


class DefaultLoopPlugin(Plugin):
    id = "agent-loop"
    requires = (Model, ToolCalls)
    provides = (Loop, LoopBuilder)
    build = staticmethod(DefaultLoop)

    async def setup(self, ctx):
        ctx.provide(LoopBuilder, self.build)
        ctx.provide(Loop, self.build(ctx.require(Model), ctx.require(ToolCalls)))
