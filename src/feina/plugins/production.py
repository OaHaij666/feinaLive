"""Studio services and the links between otherwise independent output devices."""

import asyncio

from feina.avatar import Appearance, Performance
from feina.avatar.stage import Stage
from feina.avatar.tha import THA
from feina.config import Store
from feina.kernel import Context, Plugin
from feina.live import Session
from feina.live.builtin import BILIBILI, DOUYIN, SIMULATED
from feina.live.platforms import Platforms
from feina.playout import Playback
from feina.studio.broadcast import Broadcast
from feina.studio.library import Library
from feina.studio.schema import Layout, Scenes
from feina.studio.screens import Screens
from feina.voice import Synthesizer

from .base import Workspace


class ScreensPlugin(Plugin):
    id = "screens"
    provides = (Screens,)
    sections = {"layout": Layout, "scenes": Scenes}

    async def setup(self, ctx: Context):
        screens = Screens()
        ctx.dispose(screens.close)
        ctx.provide(Screens, screens)


class LibraryPlugin(Plugin):
    id = "library"
    requires = (Workspace,)
    provides = (Library,)

    async def setup(self, ctx: Context):
        ctx.provide(Library, Library(ctx.require(Workspace).data / "songs"))


class LivePlugin(Plugin):
    id = "live"
    requires = (Screens,)
    provides = (Session, Platforms)
    only = None

    async def setup(self, ctx: Context):
        platforms = Platforms()
        session = Session(ctx.require(Screens).cast, platforms, only=self.only)
        ctx.dispose(session.close)
        ctx.provide(Platforms, platforms)
        ctx.provide(Session, session)


class RehearsalLive(LivePlugin):
    only = SIMULATED.id


class LivePlatformPlugin(Plugin):
    requires = (Platforms, Session)

    async def setup(self, ctx: Context):
        registry = ctx.require(Platforms)
        session = ctx.require(Session)
        unregister = registry.register(self.platform)

        async def dispose():
            unregister()
            await session.deactivate(self.platform.id)

        ctx.dispose(dispose)


class SimulatedPlatform(LivePlatformPlugin):
    id = "live-simulated"
    platform = SIMULATED


class BilibiliPlatform(LivePlatformPlugin):
    id = "live-bilibili"
    platform = BILIBILI


class DouyinPlatform(LivePlatformPlugin):
    id = "live-douyin"
    platform = DOUYIN


class AvatarPlugin(Plugin):
    id = "avatar"
    requires = (Workspace, Store)
    provides = (Stage, Performance)
    sections = {"avatar": Appearance}

    async def setup(self, ctx: Context):
        workspace = ctx.require(Workspace)
        store = ctx.require(Store)
        models = workspace.data / "tha"
        if not store.path.exists() and not all(
            (models / name).is_file() for name in ("decomposer.onnx", "merge.onnx")
        ):
            store.replace("avatar", {"driver": "puppet"})
        perf = Performance()
        stage = Stage(
            lambda: store["avatar"],
            perf,
            {"tha": lambda: THA(models, workspace.root / "web/portrait/feina.png")},
        )
        ctx.dispose(stage.close)
        ctx.task(stage.run())
        ctx.provide(Stage, stage)
        ctx.provide(Performance, perf)


class PlayoutPlugin(Plugin):
    id = "playout"
    requires = (Screens,)
    provides = (Playback,)

    async def setup(self, ctx: Context):
        screens = ctx.require(Screens)
        audio = Playback(screens.cast, screens.direct)

        async def watchdog():
            while True:
                await asyncio.sleep(0.15)
                audio.expire()

        ctx.dispose(audio.stop)
        ctx.task(watchdog())
        ctx.provide(Playback, audio)


class LipSync(Plugin):
    id = "lip-sync"
    requires = (Playback, Performance)

    async def setup(self, ctx: Context):
        audio = ctx.require(Playback)
        perf = ctx.require(Performance)
        ctx.dispose(audio.connect(perf.speak))


class BroadcastPlugin(Plugin):
    id = "broadcast"
    requires = (Playback, Synthesizer, Screens, Store)
    provides = (Broadcast,)

    async def setup(self, ctx: Context):
        screens = ctx.require(Screens)
        store = ctx.require(Store)
        speech = ctx.require(Synthesizer)
        broadcast = Broadcast(
            ctx.require(Playback),
            lambda: speech.bind(),
            screens.require,
            screens.control,
            lambda: store["voice"].prefetch,
        )
        ctx.dispose(broadcast.close)
        ctx.provide(Broadcast, broadcast)
