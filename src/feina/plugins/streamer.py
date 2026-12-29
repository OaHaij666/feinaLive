"""Official streamer preset and independent, retractable provider registrations."""

from dataclasses import replace
from hashlib import sha256

from feina.contracts.activity import Mode
from feina.contracts.brain import ActivityFactories, Provider
from feina.contracts.cognition import AttentionPlan, Route
from feina.kernel import Plugin
from feina.studio.director import DirectorService
from feina.studio.streamer.memory import Episodes, Reflection, Relations, WorldNotes
from feina.studio.streamer.roles import Focus, Mind, Social
from feina.studio.streamer.tasks import Worker
from feina.studio.streamer.team import Team


class Catalog:
    def __init__(self, director, db):
        self.director = director
        self.db = db
        self.providers = {}
        self.parts = {}

    def owner(self, options):
        return "character:" + (
            options.character_key
            or sha256(self.director.store["profile"].name.encode()).hexdigest()
        )

    def register(self, provider):
        # Only the built-in adapters need direct access to orchestration internals.
        return self._install(replace(provider, create=lambda env: provider.create(env.ports())))

    def _install(self, provider):
        if (
            not provider.name
            or len(provider.name) > 80
            or provider.kind not in ("mind", "social", "focus", "task")
        ):
            raise ValueError("无效活动工厂")
        if provider.name in self.providers:
            raise ValueError("活动工厂已存在")
        self.providers[provider.name] = provider

        async def unregister():
            d = self.director
            async with d.lock:
                self.providers.pop(provider.name, None)
                if d.run and (t := d.run.team):
                    if d.retiring():
                        await d._stop(d.run)
                    elif provider.kind == "task":
                        for record in tuple(t.tasks.active.values()):
                            if record["provider"] == provider.name:
                                t.tasks.finish(record, "cancelled")
                        await t.tasks.pump()
                    elif provider in t.bus.providers.values():
                        await d._stop(d.run)

        return unregister

    def contribute(self, name, component):
        if name in self.parts:
            raise ValueError("记忆来源已存在")
        self.parts[name] = component

        def remove():
            self.parts.pop(name, None)
            if self.director.run and (t := self.director.run.team):
                t.memory.version += 1
                t.memory.chat.clear()

        return remove

    def resolve(self, name):
        if name not in self.providers:
            raise ValueError("活动插件未启用")
        return self.providers[name]

    def names(self, kind):
        return [p.name for p in self.providers.values() if p.kind == kind]

    def plan(self, o):
        selection = {"mind": o.mind_provider, "social": o.social_provider}
        if o.game:
            selection["focus"] = o.focus_provider or "pilot"
        found = {slot: self.resolve(name) for slot, name in selection.items()}
        if any(p.kind != s for s, p in found.items()):
            raise ValueError("活动提供方职责不匹配")
        return found

    def validate(self, o):
        self.plan(o)
        d = self.director
        if o.speak and not (d.broadcast and d.screens.owner):
            raise ValueError("请先启用播报并打开直播页")
        games, host, reads, task = map(
            set, [o.game_tools, o.host_tools, o.read_tools, o.task_tools]
        )
        names = games | host | reads | task
        if o.mode == "rehearsal":
            if names:
                raise ValueError("排练模式不允许外部工具")
            return
        if not d.agent or d.store["text"].provider == "disabled":
            raise ValueError("请先配置模型")
        if not games and o.game and (o.focus_provider or "pilot") == "pilot":
            raise ValueError("请授权游戏观察工具")
        if not o.game and games or not reads <= games or games and not reads:
            raise ValueError("请明确选择游戏的只读观察工具")
        if games & (host | task) or host & task or names - d.available():
            raise ValueError("工具已离线、被禁用或授权范围重叠")
        if any(name not in d.registry.readonly() for name in task | reads):
            raise ValueError("只读工具必须由工具提供者声明")

    def create(self, run):
        return Team(self, run)

    def describe(self):
        return dict(
            providers={kind: self.names(kind) for kind in ("mind", "social", "focus", "task")},
            parts=list(self.parts),
            readonly=sorted(self.director.registry.readonly()),
        )


class StreamerPlugin(Plugin):
    id = "streamer"
    requires = (DirectorService,)
    provides = (ActivityFactories,)

    async def setup(self, ctx):
        d = ctx.require(DirectorService)
        catalog = Catalog(d, d.journal)
        ctx.provide(ActivityFactories, catalog)
        ctx.dispose(d.preset("streamer", catalog))

        def route(plan):
            r = d.run
            signal = plan.signal
            if not r or not r.team or r.closing or r.id != signal.scope:
                return plan
            target = "focus" if signal.source == "game-state" else "social"
            if target not in r.removers:
                return plan
            mode = signal.delivery or (Mode.PROACTIVE if signal.importance >= 0.4 else Mode.PASSIVE)
            return replace(plan, routes=(*plan.routes, Route(r.key(target), mode)))

        ctx.hook(AttentionPlan, route)


class ActorPlugin(Plugin):
    requires = (ActivityFactories,)

    async def setup(self, ctx):
        for p in self.providers:
            ctx.dispose(ctx.require(ActivityFactories)._install(p))


class MindPlugin(ActorPlugin):
    id = "streamer-mind"
    providers = (Provider("mind", "mind", Mind, ("goal.decide",)),)


class SocialPlugin(ActorPlugin):
    id = "streamer-social"
    providers = (Provider("social", "social", Social, ("speech.offer",)),)


class FocusPlugin(ActorPlugin):
    id = "streamer-focus"
    providers = (Provider("pilot", "focus", Focus, ("world.inspect", "world.control")),)


class WorkerPlugin(ActorPlugin):
    id = "streamer-task"
    providers = (
        Provider("research", "task", Worker, ("research",)),
        Provider("inquiry", "task", Worker, ("inquiry",)),
        Provider("route.compare", "task", Worker, ("route.compare",)),
    )


class EpisodesPlugin(Plugin):
    id = "streamer-episodes"
    requires = (ActivityFactories,)

    async def setup(self, ctx):
        ctx.dispose(ctx.require(ActivityFactories).contribute("episodes", Episodes()))


class RelationsPlugin(Plugin):
    id = "streamer-relations"
    requires = (ActivityFactories,)

    async def setup(self, ctx):
        ctx.dispose(ctx.require(ActivityFactories).contribute("relations", Relations()))


class ReflectionPlugin(Plugin):
    id = "streamer-reflection"
    requires = (ActivityFactories,)

    async def setup(self, ctx):
        ctx.dispose(ctx.require(ActivityFactories).contribute("reflection", Reflection()))


class WorldNotesPlugin(Plugin):
    id = "streamer-map"
    requires = (ActivityFactories,)

    async def setup(self, ctx):
        ctx.dispose(ctx.require(ActivityFactories).contribute("world-notes", WorldNotes()))
