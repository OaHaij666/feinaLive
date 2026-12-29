"""Bind role policies, normalized live input, model sessions and output independently."""

import asyncio
from collections import OrderedDict
from dataclasses import replace
from time import monotonic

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
    Signal,
)
from feina.contracts.memory import Memory
from feina.contracts.show import Director
from feina.kernel import Context, Plugin
from feina.live import Session
from feina.studio.broadcast import Broadcast
from feina.studio.director import DirectorService
from feina.studio.roles import Game, Host
from feina.studio.screens import Screens
from feina.studio.streamer.journal import Journal
from feina.tools import Registry

from .base import Workspace


class ScenePlugin(Plugin):
    id = "scene"
    requires = (Activities, Actions, Perception, Registry, Store, Screens, Workspace)
    provides = (Director, DirectorService)

    async def setup(self, ctx: Context):
        # Action recovery must remain available even with the ensemble disabled.
        journal = Journal(ctx.require(Workspace).data / "streamer.sqlite3")
        ctx.dispose(journal.close)
        director = DirectorService(
            lambda: ctx.retiring,
            ctx.require(Activities),
            ctx.require(Actions),
            ctx.require(Perception),
            ctx.require(Registry),
            ctx.require(Store),
            ctx.require(Screens),
            journal,
        )
        ctx.dispose(director.close)
        ctx.provide(Director, director)
        ctx.provide(DirectorService, director)


def current(director, signal):
    run = director.run
    return run and not run.closing and signal.scope == run.id


class HostActivityPlugin(Plugin):
    id = "host-activity"
    requires = (DirectorService,)

    async def setup(self, ctx):
        director = ctx.require(DirectorService)
        ctx.dispose(director.register("host", Host))

        def route(plan):
            signal = plan.signal
            if not current(director, signal) or director.run.team or signal.source == "game-state":
                return plan
            target = director.run.key("host")
            mode = signal.delivery or (Mode.PASSIVE if signal.importance < 0.4 else Mode.PROACTIVE)
            return replace(plan, routes=(*plan.routes, Route(target, mode)))

        ctx.hook(AttentionPlan, route, priority=-10)


class GameActivityPlugin(Plugin):
    id = "game-activity"
    requires = (DirectorService,)

    async def setup(self, ctx):
        director = ctx.require(DirectorService)
        ctx.dispose(director.register("game", Game))

        def route(plan):
            signal = plan.signal
            if (
                current(director, signal)
                and "game" in director.run.removers
                and signal.source == "game-state"
            ):
                return replace(
                    plan, routes=(*plan.routes, Route(director.run.key("game"), Mode.STEER))
                )
            return plan

        ctx.hook(AttentionPlan, route)


class ExpressionPlugin(Plugin):
    id = "reactions"
    requires = (DirectorService,)

    async def setup(self, ctx):
        director = ctx.require(DirectorService)

        def reflex(plan):
            signal = plan.signal
            if not current(director, signal) or "avatar.perform" not in director.available():
                return plan
            moods = {
                "critical": ("surprised", "tilt"),
                "defeat": ("confused", "shake"),
                "victory": ("happy", "nod"),
                "gift": ("happy", "wink"),
                "follow": ("happy", "nod"),
            }
            if signal.kind not in moods:
                return plan
            mood, gesture = moods[signal.kind]
            cue = dict(mood=mood, gesture=gesture, duration=2.5, intensity=1.0)
            reaction = Reaction(
                f"{signal.scope}:{signal.kind}",
                signal.importance,
                Command("avatar", "avatar.perform", cue),
                3,
            )
            return replace(plan, choices=(*plan.choices, reaction))

        ctx.hook(ReflexPlan, reflex)


class SceneLivePlugin(Plugin):
    id = "scene-live"
    requires = (DirectorService, Session)

    async def setup(self, ctx):
        director = ctx.require(DirectorService)
        source = ctx.require(Session)
        inbox = OrderedDict()
        wake = asyncio.Event()
        seen = OrderedDict()

        def accept(item):
            run = director.run
            if not run or run.closing or ctx.retiring:
                return
            kind = item["kind"]
            importance = {"gift": 0.95, "chat": 0.65, "follow": 0.7, "join": 0.3, "like": 0.1}[kind]
            if run.team:
                team = run.team
                team.traffic["incoming"] += 1
                team.observe_chat(item, source.active)
                if kind == "gift":
                    team.traffic["gifts"] += 1
                if kind == "chat":
                    now = monotonic()
                    bucket = (
                        run.id,
                        item["session"],
                        item.get("subject_id") or item["user"],
                        item["text"].strip(),
                    )
                    if now - seen.get(bucket, -10) < 0.3:
                        team.traffic["merged"] += 1
                        return
                    seen[bucket] = now
                    if len(seen) > 256:
                        seen.popitem(last=False)
            signal = Signal(
                kind,
                kind,
                f"{item['user']}：{item['text']}",
                importance,
                key=item["id"] if run.team else item["user"],
                scope=run.id,
                id=f"{item['session']}:{item['id']}",
            )
            if len(inbox) >= 64:
                victim = min(inbox, key=lambda k: inbox[k][1].importance)
                if run.team:
                    run.team.traffic["dropped"] += 1
                if inbox[victim][1].importance > signal.importance:
                    return
                del inbox[victim]
            inbox[signal.id] = (item["session"], signal)
            wake.set()

        async def pump():
            while True:
                await wake.wait()
                _, (sid, signal) = inbox.popitem(last=False)
                if not inbox:
                    wake.clear()
                if not source.active or source.active["id"] != sid or not current(director, signal):
                    continue
                try:
                    await director.perception.publish(signal)
                except Exception:
                    if current(director, signal):
                        director.run.error = "本次互动分发失败，请检查活动插件。"

        async def detach():
            if source.active and director.run:
                await director.close()

        ctx.dispose(detach)
        ctx.dispose(source.subscribe(accept))
        ctx.task(pump())


class SceneMemoryPlugin(Plugin):
    id = "scene-memory"
    requires = (DirectorService, Memory)

    async def setup(self, ctx):
        director = ctx.require(DirectorService)
        director.memory = ctx.require(Memory)
        ctx.dispose(lambda: setattr(director, "memory", None))


class SceneAgentPlugin(Plugin):
    id = "scene-agent"
    requires = (DirectorService, Harness, LoopBuilder, Model)

    async def setup(self, ctx):
        director = ctx.require(DirectorService)
        director.agent = (ctx.require(Harness), ctx.require(LoopBuilder), ctx.require(Model))
        ctx.dispose(director.unbind_agent)


class SceneBroadcastPlugin(Plugin):
    id = "scene-broadcast"
    requires = (DirectorService, Broadcast)

    async def setup(self, ctx):
        director = ctx.require(DirectorService)
        director.broadcast = ctx.require(Broadcast)
        ctx.dispose(director.unbind_broadcast)
