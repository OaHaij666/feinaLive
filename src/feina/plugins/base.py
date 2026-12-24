"""The installation owns schema declarations, each activation owns its resources."""

from dataclasses import dataclass
from pathlib import Path

from feina.config import Record, Store, Vault
from feina.config.catalog import Credentials
from feina.kernel import Context, Plugin


@dataclass(frozen=True, slots=True)
class Workspace:
    root: Path
    data: Path
    ports: dict[str, int]
    schemas: dict[str, type[Record]]


def schemas_for(plugins):
    result = {}
    for plugin in plugins:
        for key, schema in getattr(plugin, "sections", {}).items():
            if key in result:
                raise ValueError(f"duplicate configuration section: {key}")
            if not issubclass(schema, Record):
                raise TypeError(f"invalid configuration section: {key}")
            result[key] = schema
    return result


def environment(root, data, ports, schemas):
    class Environment(Plugin):
        id = "environment"
        provides = (Workspace,)

        async def setup(self, ctx: Context):
            ctx.provide(Workspace, Workspace(root, data.resolve(), dict(ports), dict(schemas)))

    return Environment


class Configuration(Plugin):
    id = "configuration"
    requires = (Workspace,)
    provides = (Store,)

    async def setup(self, ctx: Context):
        workspace = ctx.require(Workspace)
        store = Store(workspace.data / "settings.json", workspace.schemas)
        ctx.dispose(store.close)
        ctx.provide(Store, store)


class CredentialsPlugin(Plugin):
    id = "credentials"
    requires = (Workspace,)
    provides = (Credentials,)

    async def setup(self, ctx: Context):
        ctx.provide(Credentials, Vault(ctx.require(Workspace).data))
