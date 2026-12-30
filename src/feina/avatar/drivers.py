import re
from collections.abc import Callable
from dataclasses import dataclass

from . import Renderer


@dataclass(frozen=True, slots=True)
class Driver:
    id: str
    label: str
    module: str
    create: Callable[[], Renderer]
    fallback: bool = False


class Drivers:
    def __init__(self):
        self.entries: dict[str, Driver] = {}

    def register(self, driver: Driver):
        if not re.fullmatch(r"[a-z][a-z0-9_-]{0,31}", driver.id) or driver.id in self.entries:
            raise ValueError("渲染驱动 ID 无效或已注册")
        if not re.fullmatch(r"[a-z][a-z0-9_-]{0,63}\.js", driver.module):
            raise ValueError("请指定本地浏览器驱动模块")
        self.entries[driver.id] = driver

        def remove():
            if self.entries.get(driver.id) is driver:
                del self.entries[driver.id]

        return remove

    def resolve(self, selected, *, exclude=()):
        driver = self.entries.get(selected)
        if driver and driver not in exclude:
            return driver
        return next((d for d in self.entries.values() if d.fallback and d not in exclude), None)
