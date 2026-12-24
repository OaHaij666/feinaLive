"""Installation choices live outside the configuration plugin so it can be repaired."""

import json
from dataclasses import dataclass, field
from hashlib import sha256
from pathlib import Path
from uuid import uuid4

from feina.contracts.management import Conflict

from .catalog import CATALOG, SCHEMAS


def read(path: Path) -> bytes | None:
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return None


def fingerprint(value):
    return sha256(value).digest() if value is not None else None


def replace(path, data, expected, *, backup=False):
    body = (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode()
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.stem}.{uuid4().hex}.tmp")
    try:
        temp.write_bytes(body)
        previous = read(path)
        if fingerprint(previous) != expected:
            raise Conflict(f"{path.name} 已在其他位置改动，请重新启动工作台后再操作")
        if backup and previous is not None:
            with path.with_suffix(f".{uuid4().hex}.bak").open("xb") as saved:
                saved.write(previous)
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)
    return fingerprint(body)


def unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("重复的配置键")
    return obj


@dataclass(frozen=True)
class Selection:
    disabled: frozenset[str] = frozenset()
    implementations: dict[str, str] = field(default_factory=dict)

    @classmethod
    def parse(cls, raw):
        if raw is None:
            return cls()
        data = json.loads(raw.decode("utf8"), object_pairs_hook=unique)
        if not isinstance(data, dict) or data.keys() - {"version", "disabled", "implementations"}:
            raise ValueError("插件配置格式错误")
        version = data.get("version", 1)
        if type(version) is not int or version != 1:
            raise ValueError("不支持的插件配置版本")
        disabled = data.get("disabled", [])
        implementations = data.get("implementations", {})
        if not isinstance(disabled, list) or not isinstance(implementations, dict):
            raise ValueError("插件选择格式错误")
        if any(not isinstance(k, str) or k not in CATALOG for k in disabled) or len(
            set(disabled)
        ) != len(disabled):
            raise ValueError("停用列表中存在未知、受保护或重复的插件")
        for name, key in implementations.items():
            if (
                name not in CATALOG
                or not isinstance(key, str)
                or key not in CATALOG[name].choices()
            ):
                raise ValueError("存在未登记的插件实现")
        return cls(frozenset(disabled), implementations)

    def selected(self, name):
        return self.implementations.get(name, "default")

    def update(self, name, enabled, implementation):
        disabled = self.disabled - {name} if enabled else self.disabled | {name}
        selected = self.implementations.copy()
        if implementation is not None:
            CATALOG[name].resolve(implementation)
            if implementation == "default":
                selected.pop(name, None)
            else:
                selected[name] = implementation
        return Selection(disabled, selected)

    def dump(self):
        return dict(version=1, disabled=sorted(self.disabled), implementations=self.implementations)


class PlanFile:
    def __init__(self, data):
        self.path = data / "plugins.json"
        self.issue = None
        self.stamp = None
        try:
            raw = read(self.path)
            self.stamp = fingerprint(raw)
            self.selection = Selection.parse(raw)
        except (ValueError, RecursionError, OSError) as exc:
            self.issue = (
                str(exc) if type(exc) is ValueError else "无法读取插件配置，请检查文件格式和权限"
            )
            # Keep the repair page online, never connect a provider as a fallback.
            self.selection = Selection(frozenset(CATALOG) - {"screens"})

    def save(self, choice, *, restore=False):
        if self.issue and not restore:
            raise Conflict("请先修复插件配置")
        if restore or choice != self.selection:
            self.stamp = replace(self.path, choice.dump(), self.stamp, backup=restore)
            self.selection = choice
            self.issue = None


@dataclass(frozen=True)
class SettingsRepair:
    path: Path
    stamp: bytes
    sections: tuple[str, ...] | None

    @classmethod
    def inspect(cls, data):
        path = data / "settings.json"
        try:
            raw = read(path)
        except OSError:
            return None
        if raw is None:
            return None
        try:
            source = json.loads(raw.decode("utf8"))
            if not isinstance(source, dict):
                raise ValueError
        except (ValueError, RecursionError):
            return cls(path, fingerprint(raw), None)
        invalid = []
        for key, schema in SCHEMAS.items():
            try:
                schema.model_validate(source.get(key, {}))
            except ValueError:
                invalid.append(key)
        if not invalid:
            return None
        return cls(path, fingerprint(raw), tuple(invalid))

    def apply(self):
        raw = read(self.path)
        if fingerprint(raw) != self.stamp:
            raise Conflict("设置文件已变化，请先重试工作台配置")
        source = json.loads(raw.decode("utf8")) if self.sections else {}
        for key in self.sections or ():
            source.pop(key, None)
        if (not self.sections or "avatar" in self.sections) and not all(
            (self.path.parent / "tha" / name).is_file()
            for name in ("decomposer.onnx", "merge.onnx")
        ):
            source["avatar"] = {"driver": "puppet"}
        replace(self.path, source, self.stamp, backup=True)
