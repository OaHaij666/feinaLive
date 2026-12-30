"""One directory, independently retractable contributors, one execution path."""

from datetime import datetime

from feina.avatar import Cue, Performance
from feina.avatar.stage import Stage
from feina.config import Store
from feina.config.catalog import RuntimeSettings
from feina.contracts.tools import BeforeToolExecution, ToolCalls, ToolExecuted, ToolRequest
from feina.kernel import Context, Plugin
from feina.studio.screens import Screens
from feina.tools import Registry, Rules, Tool
from feina.tools.components import ComponentTools
from feina.tools.mcp import Connections, Servers, open_session

EMPTY = {"type": "object", "additionalProperties": False}


class ToolsPlugin(Plugin):
    id = "tools"
    requires = (Store,)
    provides = (Registry, ToolCalls)
    sections = {"tools": Rules}

    async def setup(self, ctx: Context):
        store = ctx.require(Store)

        async def allow(name, manual):
            if ctx.retiring:
                raise ValueError("工具目录正在关闭")
            allowed = await ctx.check(BeforeToolExecution, ToolRequest(name, manual))
            if ctx.retiring:
                raise ValueError("工具目录正在关闭")
            return allowed

        async def completed(name):
            if not ctx.retiring:
                await ctx.emit(ToolExecuted(name))

        registry = Registry(lambda: store["tools"], allow=allow, completed=completed)
        ctx.dispose(registry.close)
        ctx.provide(Registry, registry)
        ctx.provide(ToolCalls, registry)


class SystemTools(Plugin):
    id = "system-tools"
    requires = (Registry,)

    async def setup(self, ctx: Context):
        async def now(args):
            return {"local": datetime.now().astimezone().isoformat(timespec="seconds")}

        registry = ctx.require(Registry)
        registry.replace("system", [Tool("time", "读取本机时间", EMPTY, now, readonly=True)])
        ctx.dispose(lambda: registry.retire("system"))


class AvatarTools(Plugin):
    id = "avatar-tools"
    requires = (Registry, Performance, Stage)

    async def setup(self, ctx: Context):
        perf = ctx.require(Performance)

        async def perform(args):
            cue = Cue.model_validate(args)
            perf.play(cue)
            return cue.model_dump()

        async def reset(args):
            perf.play(None)
            return {"reset": True}

        registry = ctx.require(Registry)
        registry.replace(
            "avatar",
            [
                Tool("perform", "临时表情与动作", Cue.model_json_schema(), perform),
                Tool("reset", "结束临时动作", EMPTY, reset),
            ],
        )
        ctx.dispose(lambda: registry.retire("avatar"))


class MCPPlugin(Plugin):
    id = "mcp"
    requires = (Store, Registry)
    provides = (Connections,)
    sections = {"mcp": Servers}
    settings_policies = {"mcp": RuntimeSettings()}
    opener = staticmethod(open_session)

    async def setup(self, ctx: Context):
        connections = Connections(ctx.require(Registry), opener=self.opener)
        ctx.dispose(connections.close)
        store = ctx.require(Store)
        await connections.replace(store["mcp"].servers)

        async def apply(settings):
            await connections.replace(settings.servers)

        ctx.dispose(store.bind("mcp", apply=apply, ready=lambda: not ctx.retiring))
        ctx.provide(Connections, connections)


class ComponentPlugin(Plugin):
    id = "component-tools"
    requires = (Registry, Screens)
    provides = (ComponentTools,)

    async def setup(self, ctx: Context):
        screens = ctx.require(Screens)
        ui = ComponentTools(ctx.require(Registry), screens.direct)
        # Replies must still reach pending requests while the service is draining.
        ctx.dispose(screens.bind_tools(ui.finish, ui.detach))
        ctx.dispose(ui.close)
        if screens.owner and screens.declarations:
            ui.register(screens.declarations)
        ctx.provide(ComponentTools, ui)
