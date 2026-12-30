"""Application composition root. The host owns the kernel, not business resources."""

from contextlib import asynccontextmanager
from dataclasses import dataclass

from feina.gateway.apps import Applications, offline
from feina.kernel import Context, Kernel, Plugin
from feina.plugins.base import Workspace, environment
from feina.plugins.models import EmbeddingPlugin, TextPlugin, VoicePlugin
from feina.studio.runtime import Studio

from .catalog import BUILTINS as BUILTINS
from .catalog import SCHEMAS as SCHEMAS
from .management import Management


def gateway(studio, management):
    class GatewayPlugin(Plugin):
        id = "gateway"
        requires = (Workspace,)
        provides = (Applications,)

        async def setup(self, ctx: Context):
            apps = Applications(ctx.require(Workspace).root, studio, management)
            ctx.dispose(apps.close)
            ctx.provide(Applications, apps)

    return GatewayPlugin


@dataclass(frozen=True)
class Application:
    kernel: Kernel
    studio: Studio

    def endpoint(self, role):
        async def dispatch(scope, receive, send):
            try:
                apps = self.kernel.require(Applications)
            except LookupError:
                return await offline(scope, receive, send)
            await apps.serve(role, scope, receive, send)

        return dispatch


@asynccontextmanager
async def assemble(root, data, ports, *, recover=True):
    async with Kernel() as kernel:
        studio = Studio(
            kernel.require,
            dict(ports),
            {
                plugin.options.kind: plugin.options
                for plugin in (TextPlugin, VoicePlugin, EmbeddingPlugin)
            },
            VoicePlugin.list_voices,
        )
        management = Management(kernel, data, studio.service_changes)
        await management.start(
            environment(root, data, ports, SCHEMAS), gateway(studio, management), recover=recover
        )
        yield Application(kernel, studio)


@asynccontextmanager
async def build(root, data, ports):
    """Compatibility entry for callers that only need the studio view."""
    async with assemble(root, data, ports) as app:
        yield app.studio
