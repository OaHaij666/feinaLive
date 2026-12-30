from feina.avatar import Performance, Puppet
from feina.avatar.drivers import Driver, Drivers
from feina.avatar.output import PortraitOutput
from feina.avatar.stage import Stage
from feina.avatar.tha import THA
from feina.kernel import Context, Plugin

from .base import Workspace


class PerformancePlugin(Plugin):
    id = "avatar-performance"
    provides = (Performance,)

    async def setup(self, ctx: Context):
        ctx.provide(Performance, Performance())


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
