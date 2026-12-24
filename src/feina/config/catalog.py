from dataclasses import dataclass, field
from typing import Protocol

from . import Route


@dataclass(frozen=True)
class Preset:
    name: str
    protocol: str
    url: str = ""
    model: str = ""
    voice: str = ""
    needs_key: bool = True
    capabilities: tuple[str, ...] = ()
    model_hint: str = ""
    features: tuple[str, ...] = ()


class Credentials(Protocol):
    def read(self, account: str) -> str: ...
    def write(self, account: str, value: str) -> None: ...


@dataclass
class Options:
    """Public presets and route validation are independent of credential availability."""

    kind: str
    options: dict[str, Preset]
    implementations: dict

    def bind(self, vault: Credentials):
        return Catalog(self.kind, self.options, self.implementations, vault)

    def validate(self, route):
        option = self.options.get(route.provider)
        if not option:
            raise ValueError("未知服务")
        if option.url and not route.url:
            raise ValueError("请填写服务地址")
        if (option.model or option.model_hint) and not route.model:
            raise ValueError("请填写模型名")
        if option.voice and not route.voice:
            raise ValueError("请填写音色 ID")
        if not option.url and route.url:
            raise ValueError("本地实现不接受远程地址")
        if option.protocol not in self.implementations:
            raise ValueError("服务适配器未注册")
        return option

    def describe(self):
        return {
            key: {
                "name": option.name,
                "protocol": option.protocol,
                "url": option.url,
                "model": option.model,
                "voice": option.voice,
                "needs_key": option.needs_key,
                "capabilities": option.capabilities,
                "model_hint": option.model_hint,
                "features": option.features,
            }
            for key, option in self.options.items()
        }


@dataclass
class Catalog(Options):
    vault: Credentials = field(repr=False)

    def resolve(self, route: Route):
        option = self.validate(route)
        key = self.vault.read(route.account(self.kind)) if option.url else ""
        if option.needs_key and not key:
            raise ValueError("请先在服务配置中设置密钥")
        return self.implementations[option.protocol], key
