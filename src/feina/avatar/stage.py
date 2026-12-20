import asyncio
import logging
from collections import deque
from contextlib import contextmanager
from dataclasses import asdict
from statistics import median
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
        self.samples = deque(maxlen=120)
        self.skipped = 0
        self.sent = 0

    @contextmanager
    def subscribe(self):
        q = asyncio.Queue(maxsize=1)
        self.clients.add(q)
        if self.packet and self.driver == self.settings().driver:
            q.put_nowait((self.settings().scale, self.packet))
        try:
            yield q
        finally:
            self.clients.discard(q)

    def status(self):
        return dict(
            viewers=len(self.clients),
            frames=self.sent,
            replaced=self.skipped,
            render_ms=round(median(self.samples), 2) if self.samples else None,
            cache_hits=getattr(self.renderer, "hits", 0),
            driver=self.driver,
            device=getattr(self.renderer, "device", None),
            error=self.error,
            available=["puppet", *self.factories],
        )

    async def run(self):
        while True:
            # Allow the event loop to dispatch receipts between renders. Count inference
            # time against the frame budget instead of adding a fixed post-frame delay.
            interval = 1 / self.settings().fps if self.clients else 0.05
            await asyncio.sleep(
                max(0, interval - (monotonic() - self.used)) if self.clients else interval
            )
            if not self.clients:
                if monotonic() - self.used > 10:
                    self.renderer = None
                    self.driver = ""
                    self.samples.clear()
                    self.last = None
                    self.packet = None
                continue
            self.used = monotonic()
            look = self.settings()
            if self.driver != look.driver:
                self.driver = look.driver
                self.renderer = None
                self.last = None
                self.error = ""
                self.samples.clear()
                self.packet = None
                if self.driver != "puppet":
                    try:
                        self.renderer = await asyncio.to_thread(self.factories[self.driver])
                    except Exception as exc:
                        logging.getLogger(__name__).warning(
                            "renderer_fallback %s", type(exc).__name__
                        )
                        self.error = "推理不可用，已切换至轻量形象。请检查模型与依赖。"
            if self.settings().driver != look.driver or not self.clients:
                continue
            pose = self.performance.sample(look)
            if self.last == (pose, look.scale):
                continue
            self.last = (pose, look.scale)
            if self.renderer:
                try:
                    start = monotonic()
                    rendered = await asyncio.to_thread(self.renderer.render, pose)
                    if self.settings().driver != look.driver:
                        self.last = None
                        continue
                    self.packet = rendered
                    self.samples.append((monotonic() - start) * 1000)
                except Exception:
                    self.renderer = None
                    self.error = "推理中断，已切换至轻量形象。"
            if not self.renderer:
                self.packet = {"pose": asdict(pose)}
            self.sent += 1
            for client in self.clients:
                if client.full():
                    self.skipped += 1
                    client.get_nowait()
                client.put_nowait((look.scale, self.packet))
