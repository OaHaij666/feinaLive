from dataclasses import replace

from feina.config import Store
from feina.contracts.activity import Activities, Mode
from feina.contracts.agent import Harness, LoopBuilder, Model
from feina.contracts.cognition import (
    Actions,
    AttentionPlan,
    Command,
    Perception,
    Reaction,
    ReflexPlan,
    Route,
)
from feina.contracts.memory import Memory
from feina.contracts.show import Director
from feina.kernel import Context, Plugin
from feina.studio.broadcast import Broadcast
from feina.studio.director import DirectorService
from feina.tools import Registry


class ScenePlugin(Plugin):
    id = "scene"
    requires = (
        Activities,
        Actions,
        Perception,
        Memory,
        Registry,
        Store,
    )
    provides = (Director,)

    async def setup(self, ctx: Context):
        director = DirectorService(
            ctx,
            ctx.require(Activities),
            ctx.require(Actions),
            ctx.require(Perception),
            ctx.require(Memory),
            ctx.require(Registry),
            ctx.require(Store),
        )

        def route(plan):
            if plan.routes or not director.run:
                return plan
            signal = plan.signal
            target = director.run.host
            mode = signal.delivery or Mode.PROACTIVE
            return replace(plan, routes=(Route(target, mode),))

        def reflex(plan):
            signal = plan.signal
            if signal.source != "game" or signal.kind not in ("critical", "defeat"):
                return plan
            cue = {
                "mood": "surprised",
                "gesture": "tilt",
                "duration": 2.5,
                "intensity": 1.0,
            }
            return replace(
                plan,
                choices=(
                    Reaction(
                        "game-critical-reaction",
                        0.95,
                        Command("avatar", "avatar.perform", cue),
                        3,
                    ),
                ),
            )

        ctx.hook(AttentionPlan, route)
        ctx.hook(ReflexPlan, reflex)
        ctx.dispose(director.close)
        ctx.provide(Director, director)


class SceneAgentPlugin(Plugin):
    id = "scene-agent"
    requires = (Director, Harness, LoopBuilder, Model)

    async def setup(self, ctx: Context):
        director = ctx.require(Director)
        director.bind_agent(ctx.require(Harness), ctx.require(LoopBuilder), ctx.require(Model))
        ctx.dispose(director.unbind_agent)


class SceneBroadcastPlugin(Plugin):
    id = "scene-broadcast"
    requires = (Director, Broadcast)

    async def setup(self, ctx: Context):
        director = ctx.require(Director)
        director.bind_broadcast(ctx.require(Broadcast))
        ctx.dispose(director.unbind_broadcast)
