"""Settings persistence. Module schemas are supplied by the composition root."""

import json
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
    def __init__(self, path: Path, schemas):
        self.path = path
        path.parent.mkdir(exist_ok=True, parents=True)
        self.schemas = dict(schemas)
        self._closed = False
        self._applications = {}
        self._revisions = {key: uuid4().hex for key in schemas}
        self._effective = {}
        source = json.loads(path.read_text(encoding="utf8")) if path.exists() else {}
        if not isinstance(source, dict):
            raise ValueError("配置文件必须为 JSON 对象")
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

        def remove():
            if self._applications.get(key) is binding:
                del self._applications[key]
                self._effective.pop(key, None)

        return remove

    def binding(self, key):
        binding = self._applications.get(key)
        return binding if binding and binding[2]() else (None, None, None)

    def revision(self, key):
        return self._revisions[key]

    def effective(self, key):
        return self._effective.get(key) if self.binding(key)[2] else None

    def mark_applied(self, key, revision, binding):
        if self.binding(key) == binding and self.revision(key) == revision:
            self._effective[key] = revision

    def replace(self, key, data):
        if self._closed:
            raise RuntimeError("配置实例已关闭")
        if key not in self.schemas:
            raise KeyError(key)
        record = self.schemas[key].model_validate(data)
        items = {**self._items, key: record}
        temp = self.path.with_suffix(".tmp")
        temp.write_text(
            json.dumps(
                {**self._inactive, **{k: v.model_dump(mode="json") for k, v in items.items()}},
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf8",
        )
        temp.replace(self.path)
        self._items = items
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
