from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

from .protocols import Connector


@dataclass(frozen=True, slots=True)
class Platform:
    id: str
    label: str
    mode: Literal["direct", "relay", "local"]
    validate: Callable[[str], None]
    connector: Connector | None = None
    default_room: str = ""
    idle: str = "已连接"
    online: str = "已连接"
    offline: str = "中继已断开"
    lease: float = 30

    def describe(self):
        return dict(id=self.id, label=self.label, mode=self.mode, default_room=self.default_room)


class Platforms:
    def __init__(self):
        self.items: dict[str, Platform] = {}

    def register(self, item: Platform):
        if not item.id or item.id in self.items:
            raise ValueError("直播平台 ID 无效或已注册")
        if (item.mode == "direct") != bool(item.connector) or item.lease <= 0:
            raise ValueError("直播平台接入配置无效")
        self.items[item.id] = item

        def remove():
            if self.items.get(item.id) is item:
                del self.items[item.id]

        return remove
