"""Studio services and the links between otherwise independent output devices."""

import asyncio

from feina.avatar import Appearance, Performance, Puppet
from feina.avatar.drivers import Driver, Drivers
from feina.avatar.output import PortraitOutput
from feina.avatar.stage import Stage
from feina.avatar.tha import THA
from feina.config import Store
from feina.kernel import Context, Plugin
from feina.live import Session
from feina.live.bilibili import bilibili
from feina.playout import Playback
from feina.studio.broadcast import Broadcast
from feina.studio.library import Library
from feina.studio.schema import Layout, Scenes
from feina.studio.screens import Screens
from feina.studio.video import GameVideo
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


class GameVideoPlugin(Plugin):
    id = "game-video"
    provides = (GameVideo,)

    async def setup(self, ctx: Context):
        video = GameVideo()
        ctx.dispose(video.close)
        ctx.provide(GameVideo, video)


class LibraryPlugin(Plugin):
    id = "library"
    requires = (Workspace,)
    provides = (Library,)

    async def setup(self, ctx: Context):
        ctx.provide(Library, Library(ctx.require(Workspace).data / "songs"))


class LivePlugin(Plugin):
    id = "live"
    requires = (Screens,)
    provides = (Session,)

    def create(self, send):
        return Session(send, {"bilibili": bilibili})

    async def setup(self, ctx: Context):
        session = self.create(ctx.require(Screens).cast)
        ctx.dispose(session.close)
        ctx.provide(Session, session)


class RehearsalLive(LivePlugin):
    def create(self, send):
        return Session(send, {}, platforms=("simulated",))


class PerformancePlugin(Plugin):
    id = "avatar-performance"
    provides = (Performance,)

    async def setup(self, ctx: Context):
        ctx.provide(Performance, Performance())


class AvatarPlugin(Plugin):
    id = "avatar"
    requires = (Workspace, Store, Performance)
    provides = (Stage, Drivers)
    sections = {"avatar": Appearance}

    async def setup(self, ctx: Context):
        workspace = ctx.require(Workspace)
        store = ctx.require(Store)
        models = workspace.data / "tha"
        if not store.path.exists() and not all(
            (models / name).is_file() for name in ("decomposer.onnx", "merge.onnx")
        ):
            store.replace("avatar", {"driver": "puppet"})
        drivers = Drivers()
        stage = Stage(lambda: store["avatar"], ctx.require(Performance), drivers)
        ctx.dispose(stage.close)
        ctx.task(stage.run())
        ctx.provide(Stage, stage)
        ctx.provide(Drivers, drivers)


class PuppetDriver(Plugin):
    id = "avatar-puppet"
    requires = (Drivers,)

    async def setup(self, ctx: Context):
        ctx.dispose(
            ctx.require(Drivers).register(
                Driver("puppet", "轻量立绘", "puppet.js", Puppet, fallback=True),
            )
        )


class THADriver(Plugin):
    id = "avatar-tha"
    requires = (Drivers, Workspace)

    async def setup(self, ctx: Context):
        workspace = ctx.require(Workspace)
        ctx.dispose(
            ctx.require(Drivers).register(
                Driver(
                    "tha",
                    "THA3 · 本地推理",
                    "png.js",
                    lambda: THA(workspace.data / "tha", workspace.root / "web/portrait/feina.png"),
                )
            )
        )


class PortraitOutputPlugin(Plugin):
    id = "avatar-output"
    requires = (Stage,)
    provides = (PortraitOutput,)

    async def setup(self, ctx: Context):
        output = PortraitOutput(ctx.require(Stage))
        ctx.dispose(output.close)
        ctx.provide(PortraitOutput, output)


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
    requires = (Playback, Performance, Stage)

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
