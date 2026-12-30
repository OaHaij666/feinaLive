import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Protocol
from uuid import uuid4

from keyring.errors import KeyringError

from . import Route


@dataclass(frozen=True)
class RuntimeSettings:
    """The installed section can be saved while its activation is offline."""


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

    def bind(self, vault: Credentials, account=None):
        return Catalog(self.kind, self.options, self.implementations, vault, account)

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
        if option.protocol != "none" and option.protocol not in self.implementations:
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


def read_key(vault, route, kind, *, required=False, account=None):
    if vault is None:
        if required:
            raise ValueError("系统凭据服务未启用")
        return ""
    try:
        key = route.account(kind)
        return vault.read(account(key) if account else key)
    except KeyringError as exc:
        if required:
            raise ValueError("系统凭据库不可用，请检查系统设置") from exc
        return ""


@dataclass
class Catalog(Options):
    vault: Credentials = field(repr=False)
    account: Callable[[str], str] | None = None

    def resolve(self, route: Route):
        option = self.validate(route)
        if option.protocol == "none":
            raise ValueError("请先选择模型服务")
        key = (
            read_key(self.vault, route, self.kind, required=option.needs_key, account=self.account)
            if option.url
            else ""
        )
        if option.needs_key and not key:
            raise ValueError("请先在服务配置中设置密钥")
        return self.implementations[option.protocol], key


@dataclass(frozen=True)
class RouteSettings(RuntimeSettings):
    options: Options
    validate_model: Callable[[str], None] | None = None
    list_voices: Callable[[], Awaitable[list[str]]] | None = None

    def save(self, store, record, secret, vault):
        option = self.options.validate(record)
        if self.validate_model:
            self.validate_model(record.model)
        if not option.url:
            secret = None
        if secret is not None and (not isinstance(secret, str) or len(secret) > 1800):
            raise ValueError("无效密钥")
        if option.needs_key and not (
            secret
            if secret is not None
            else read_key(
                vault, record, self.options.kind, required=True, account=store.credential_account
            )
        ):
            raise ValueError("该服务需要密钥")
        kind = self.options.kind
        if secret is None:
            try:
                return store.replace(kind, record.model_dump())
            except OSError as exc:
                raise ValueError("配置文件保存失败") from exc
        if vault is None:
            raise ValueError("系统凭据服务未启用")
        account = record.account(kind)
        previous = store.credential_account(account)
        slot = uuid4().hex
        staged = f"{account}.{slot}"
        try:
            vault.write(staged, secret)
        except KeyringError as exc:
            self._discard(vault, staged)
            raise ValueError("系统凭据库写入失败，配置未保存") from exc
        try:
            saved = store.replace(kind, record.model_dump(), credential=(account, slot))
        except OSError as exc:
            self._discard(vault, staged)
            raise ValueError("配置文件保存失败，当前凭据未改变") from exc
        if previous != account:
            self._discard(vault, previous)
        return saved

    @staticmethod
    def _discard(vault, account):
        try:
            vault.write(account, "")
        except Exception:
            logging.getLogger(__name__).warning("credential_cleanup_failed")
