"""Application composition root. The host owns the kernel, not business resources."""

from contextlib import asynccontextmanager
from dataclasses import dataclass

from feina.gateway.apps import Applications, offline
from feina.kernel import Context, Kernel, Plugin
from feina.plugins.base import Configuration, CredentialsPlugin, Workspace, environment, schemas_for
from feina.plugins.models import TextPlugin, VoicePlugin
from feina.plugins.production import (
    AvatarPlugin,
    BroadcastPlugin,
    LibraryPlugin,
    LipSync,
    LivePlugin,
    PlayoutPlugin,
    ScreensPlugin,
)
from feina.plugins.tools import AvatarTools, ComponentPlugin, MCPPlugin, SystemTools, ToolsPlugin
from feina.studio.runtime import Studio

BUILTINS = (
    Configuration,
    CredentialsPlugin,
    ScreensPlugin,
    LibraryPlugin,
    ToolsPlugin,
    SystemTools,
    ComponentPlugin,
    MCPPlugin,
    TextPlugin,
    VoicePlugin,
    LivePlugin,
    AvatarPlugin,
    AvatarTools,
    PlayoutPlugin,
    LipSync,
    BroadcastPlugin,
)
SCHEMAS = schemas_for((Studio, *BUILTINS))


def gateway(studio):
    class GatewayPlugin(Plugin):
        id = "gateway"
        requires = (Workspace,)
        provides = (Applications,)

        async def setup(self, ctx: Context):
            apps = Applications(ctx.require(Workspace).root, studio)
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
async def assemble(root, data, ports):
    async with Kernel() as kernel:
        await kernel.load(environment(root, data, ports, SCHEMAS))
        studio = Studio(
            kernel.require,
            dict(ports),
            {plugin.options.kind: plugin.options for plugin in (TextPlugin, VoicePlugin)},
            VoicePlugin.list_voices,
        )
        for plugin in (*BUILTINS, gateway(studio)):
            try:
                await kernel.load(plugin)
            except ExceptionGroup as errors:
                # Preserve the CLI's specific, redacted configuration diagnostics.
                if len(errors.exceptions) == 1 and isinstance(
                    errors.exceptions[0], (ValueError, OSError)
                ):
                    raise errors.exceptions[0] from None
                raise
        yield Application(kernel, studio)


@asynccontextmanager
async def build(root, data, ports):
    """Compatibility entry for callers that only need the studio view."""
    async with assemble(root, data, ports) as app:
        yield app.studio
