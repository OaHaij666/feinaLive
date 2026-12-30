from collections.abc import Awaitable, Callable

from feina.avatar.stage import Stage
from feina.config import Store
from feina.config.catalog import Credentials, Options, read_key
from feina.text.providers import generation_model
from feina.tools.mcp import Connections

from .screens import Screens
from .services import Service, View


class Settings(View):
    store = Service(Store)
    vault = Service(Credentials)
    stage = Service(Stage)

    def __init__(
        self, lookup, catalogs: dict[str, Options], list_voices: Callable[[], Awaitable[list[str]]]
    ):
        super().__init__(lookup)
        self.catalogs = catalogs
        self.list_voices = list_voices

    async def describe(self):
        try:
            voices = await self.list_voices()
        except Exception:
            voices = []
        store = self.store
        result = store.snapshot()
        vault = self.optional(Credentials)
        for k in self.catalogs.keys() & result.keys():
            result[k]["has_key"] = bool(vault and store[k].url and read_key(vault, store[k], k))
        return dict(
            current=result,
            voices=voices,
            presets={k: catalog.describe() for k, catalog in self.catalogs.items()},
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
            if key == "text":
                generation_model(record.model)
            if preset.url:
                account = record.account(key)
                if secret is not None and (not isinstance(secret, str) or len(secret) > 1800):
                    raise ValueError("无效密钥")
                if preset.needs_key and not (
                    secret
                    if secret is not None
                    else read_key(self.vault, record, key, required=True)
                ):
                    raise ValueError("该服务需要密钥")
                if secret is not None:
                    self.vault.write(account, secret)
        if key == "avatar" and record.driver not in self.stage.status()["available"]:
            raise ValueError("未注册的渲染器")
        saved = self.store.replace(key, record.model_dump()).model_dump()
        if key == "layout" and (screens := self.optional(Screens)):
            screens.prune({item.key for item in record.items or []})
            screens.cast("layout", saved)
        if key == "mcp" and (mcp := self.optional(Connections)):
            await mcp.replace(record.servers)
        return saved
