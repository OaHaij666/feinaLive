from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass

from feina.avatar.stage import Stage
from feina.config import Store
from feina.config.catalog import Catalog, Credentials
from feina.tools.mcp import Connections

from .screens import Screens


@dataclass
class Settings:
    store: Store
    vault: Credentials
    catalogs: dict[str, Catalog]
    screens: Screens
    stage: Stage
    mcp: Connections
    list_voices: Callable[[], Awaitable[list[str]]]

    async def describe(self):
        try:
            voices = await self.list_voices()
        except Exception:
            voices = []
        result = {k: self.store[k].model_dump() for k in self.store.schemas}
        for k in self.catalogs:
            result[k]["has_key"] = bool(
                self.store[k].url and self.vault.read(self.store[k].account(k))
            )
        return dict(
            current=result,
            voices=voices,
            presets={
                k: {name: asdict(opt) for name, opt in catalog.options.items()}
                for k, catalog in self.catalogs.items()
            },
        )

    async def compare_and_update(self, key, expected, value):
        # The store is owned by one event loop. No await before store.replace.
        if self.store[key].model_dump() != expected:
            return None
        return await self.update(key, value)

    async def update(self, key, body):
        if key not in self.store.schemas:
            raise ValueError("未知配置项")
        body = body.copy()
        secret = body.pop("secret", None) if key in self.catalogs else None
        record = self.store.schemas[key].model_validate(body)
        if key in self.catalogs:
            preset = self.catalogs[key].validate(record)
            if preset.url:
                account = record.account(key)
                if secret is not None and (not isinstance(secret, str) or len(secret) > 1800):
                    raise ValueError("无效密钥")
                if preset.needs_key and not (
                    secret if secret is not None else self.vault.read(account)
                ):
                    raise ValueError("该服务需要密钥")
                if secret is not None:
                    self.vault.write(account, secret)
        if key == "avatar" and record.driver not in self.stage.status()["available"]:
            raise ValueError("未注册的渲染器")
        saved = self.store.replace(key, record.model_dump()).model_dump()
        if key == "layout":
            self.screens.prune({item.key for item in record.items or []})
            self.screens.cast("layout", saved)
        if key == "mcp":
            await self.mcp.replace(record.servers)
        return saved
