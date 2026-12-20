import asyncio
from contextlib import contextmanager
from dataclasses import asdict
from time import monotonic


class Stage:
    """Single renderer per program. Slow viewers can only hold one pending frame."""

    def __init__(self, settings, performance, factories):
        self.settings = settings
        self.performance = performance
        self.factories = factories
        self.clients = set()
        self.renderer = None
        self.driver = ""
        self.error = ""
        self.last = None
        self.packet = None
        self.used = 0

    @contextmanager
    def subscribe(self):
        q = asyncio.Queue(maxsize=1)
        self.clients.add(q)
        if self.packet:
            q.put_nowait((self.settings().scale, self.packet))
        try:
            yield q
        finally:
            self.clients.discard(q)

    def status(self):
        return dict(
            viewers=len(self.clients),
            driver=self.driver,
            device=getattr(self.renderer, "device", None),
            error=self.error,
            available=["puppet", *self.factories],
        )

    async def run(self):
        while True:
            await asyncio.sleep(0.025 if not self.clients else 0.008)
            if not self.clients:
                if monotonic() - self.used > 10:
                    self.renderer = None
                    self.driver = ""
                    self.last = None
                    self.packet = None
                continue
            self.used = monotonic()
            look = self.settings()
            pose = self.performance.sample(look)
            if self.driver != look.driver:
                self.driver = look.driver
                self.renderer = None
                self.last = None
                self.error = ""
                if self.driver != "puppet":
                    try:
                        self.renderer = await asyncio.to_thread(self.factories[self.driver])
                    except Exception:
                        self.error = "推理不可用，已切换至轻量形象。请检查模型与依赖。"
            if self.last == (pose, look.scale):
                continue
            self.last = (pose, look.scale)
            if self.renderer:
                try:
                    self.packet = await asyncio.to_thread(self.renderer.render, pose)
                except Exception:
                    self.renderer = None
                    self.error = "推理中断，已切换至轻量形象。"
            if not self.renderer:
                self.packet = {"pose": asdict(pose)}
            for client in self.clients:
                if client.full():
                    client.get_nowait()
                client.put_nowait((look.scale, self.packet))
