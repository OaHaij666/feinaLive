"""Settings persistence. Module schemas are supplied by the composition root."""

import asyncio
import json
import re
from hashlib import sha256
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, field_validator


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, allow_inf_nan=False)


def endpoint(value):
    try:
        parsed = urlsplit(value)
        port = parsed.port
    except ValueError as exc:
        raise ValueError("服务地址或端口无效") from exc
    if (
        port == 0
        or any(c.isspace() or ord(c) < 32 or c == "\\" for c in value)
        or not parsed.hostname
        or parsed.username is not None
        or "?" in value
        or "#" in value
        or parsed.scheme not in ("http", "https")
        or (parsed.scheme == "http" and parsed.hostname not in ("localhost", "127.0.0.1", "::1"))
    ):
        raise ValueError("请使用 HTTPS 或本机地址，不要在 URL 中填写密钥")
    return value.rstrip("/")


class Route(Record):
    provider: str = Field(min_length=1, max_length=48)
    url: str = Field(default="", max_length=512)
    model: str = Field(default="", max_length=128)
    voice: str = Field(default="", max_length=128)

    @field_validator("url")
    @classmethod
    def validate_url(cls, v):
        return endpoint(v) if v else ""

    def account(self, kind):
        return sha256(f"{kind}|{self.provider}|{self.url}".encode()).hexdigest()


class Store:
    _credential_section = "_credential_slots"

    def __init__(self, path: Path, schemas):
        self.path = path
        path.parent.mkdir(exist_ok=True, parents=True)
        self.schemas = dict(schemas)
        self._closed = False
        self._applications = {}
        self._applying = {}
        self._revisions = {key: uuid4().hex for key in schemas}
        self._effective = {}
        source = json.loads(path.read_text(encoding="utf8")) if path.exists() else {}
        if not isinstance(source, dict):
            raise ValueError("配置文件必须为 JSON 对象")
        slots = source.pop(self._credential_section, {})
        if not isinstance(slots, dict) or any(
            not isinstance(slot, str)
            or not re.fullmatch(r"[a-f0-9]{32}", slot)
            or not re.fullmatch(r"[a-f0-9]{64}", account)
            for account, slot in slots.items()
        ):
            raise ValueError("密钥版本索引无效")
        self._credential_slots = slots
        # Preserve sections from other installations without exposing them to the UI.
        self._inactive = {k: v for k, v in source.items() if k not in schemas}
        self._items = {k: s.model_validate(source.get(k, {})) for k, s in schemas.items()}

    def __getitem__(self, key):
        return self._items[key]

    def keys(self):
        return tuple(self.schemas)

    def snapshot(self):
        """Return a JSON-safe copy suitable for conditional updates and diagnostics."""
        return {k: v.model_dump(mode="json") for k, v in self._items.items()}

    def close(self):
        self._closed = True
        self._applications.clear()

    def bind(self, key, *, validate=None, apply=None, ready=lambda: True):
        if self._closed or key not in self.schemas or key in self._applications:
            raise RuntimeError("配置分区无法绑定")
        binding = (validate, apply, ready)
        self._applications[key] = binding
        self._effective[key] = self.revision(key)

        async def remove():
            if self._applications.get(key) is binding:
                del self._applications[key]
                self._effective.pop(key, None)
                if task := self._applying.get(key):
                    await asyncio.wait((task,))

        return remove

    def binding(self, key):
        binding = self._applications.get(key)
        return binding if binding and binding[2]() else (None, None, None)

    def applying(self, key):
        return key in self._applying

    def start_application(self, key, operation):
        async def finish():
            try:
                await operation()
            finally:
                self._applying.pop(key, None)

        task = asyncio.create_task(finish())
        task.add_done_callback(lambda item: None if item.cancelled() else item.exception())
        self._applying[key] = task
        return task

    def revision(self, key):
        return self._revisions[key]

    def effective(self, key):
        return self._effective.get(key) if self.binding(key)[2] else None

    def mark_applied(self, key, revision, binding):
        if self.binding(key) == binding and self.revision(key) == revision:
            self._effective[key] = revision

    def credential_account(self, account):
        slot = self._credential_slots.get(account)
        return f"{account}.{slot}" if slot else account

    def replace(self, key, data, *, credential=None):
        if self._closed:
            raise RuntimeError("配置实例已关闭")
        if key not in self.schemas:
            raise KeyError(key)
        record = self.schemas[key].model_validate(data)
        items = {**self._items, key: record}
        slots = self._credential_slots
        if credential:
            account, slot = credential
            slots = {**slots, account: slot}
        stored = {**self._inactive, **{k: v.model_dump(mode="json") for k, v in items.items()}}
        if slots:
            stored[self._credential_section] = slots
        temp = self.path.with_suffix(".tmp")
        try:
            temp.write_text(json.dumps(stored, ensure_ascii=False, indent=2), encoding="utf8")
            temp.replace(self.path)
        finally:
            try:
                temp.unlink(missing_ok=True)
            except OSError:
                pass
        self._items = items
        self._credential_slots = slots
        self._revisions[key] = uuid4().hex
        return record

    def compare_and_replace(self, key, expected, data):
        """Replace one record only when the caller still owns its last snapshot."""
        if self[key].model_dump(mode="json") != expected:
            return None
        return self.replace(key, data)


class Vault:
    def __init__(self, scope):
        self.scope = "FeinaLive.v2." + sha256(str(scope).encode()).hexdigest()[:12]

    def read(self, account):
        import keyring

        return keyring.get_password(self.scope, account) or ""

    def write(self, account, value):
        import keyring

        if value:
            keyring.set_password(self.scope, account, value)
        elif self.read(account):
            keyring.delete_password(self.scope, account)
