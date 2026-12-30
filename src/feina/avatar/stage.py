import asyncio
import logging
from collections import deque
from contextlib import contextmanager
from dataclasses import dataclass
from statistics import median
from time import monotonic


@dataclass(frozen=True, slots=True)
class Frame:
    revision: int
    module: str | None
    scale: float
    data: bytes | dict | None


class RetirementFailed(RuntimeError):
    pass


class Stage:
    """Single renderer per program. Slow viewers can only hold one pending frame."""

    def __init__(self, settings, performance, drivers):
        self.settings = settings
        self.performance = performance
        self.drivers = drivers
        self.selected = None
        self.active_driver = None
        self.failed = set()
        self.revision = 0
        self.clients = set()
        self.renderer = None
        self.driver = ""
        self.error = ""
        self.retirement_failed = False
        self.last = None
        self.packet = None
        self.used = 0
        self.samples = deque(maxlen=120)
        self.skipped = 0
        self.sent = 0
        self.native = None
        self._native_closing = False
        self.closed = False
        self._renderer_lock = asyncio.Lock()

    def register_driver(self, driver):
        remove = self.drivers.register(driver)

        async def retire():
            remove()
            async with self._renderer_lock:
                if self.active_driver is driver:
                    await self._change(self.settings(), None)
                self.failed.discard(driver)

        return retire

    def unsubscribe(self, queue):
        self.clients.discard(queue)
        if queue.full():
            queue.get_nowait()
        queue.put_nowait(None)

    async def _render_thread(self, fn, *args):
        # Cancelling the asyncio waiter cannot stop a native inference already in progress.
        self.native = asyncio.create_task(asyncio.to_thread(fn, *args))
        try:
            result = await asyncio.shield(self.native)
        except asyncio.CancelledError:
            # close() owns the in-flight task and any renderer it returns.
            raise
        except Exception:
            self.native = None
            raise
        self.native = None
        return result

    async def close(self):
        self.closed = True
        for queue in tuple(self.clients):
            self.unsubscribe(queue)
        self.packet = None
        if self.native is not None:
            # A late native result is discarded. Never start another renderer on top of it.
            self.native.add_done_callback(
                lambda task: None if task.cancelled() else task.exception()
            )
            _, pending = await asyncio.wait([self.native], timeout=30)
            if pending:
                raise RuntimeError("渲染器仍在运行")
            task, self.native = self.native, None
            if self._native_closing:
                if task.cancelled() or task.exception():
                    self.retirement_failed = True
                    self.error = "旧渲染器退出失败，已停止切换，请重启工作台。"
                    raise RetirementFailed(self.error)
                self.renderer = self.active_driver = None
                self.driver = ""
            elif not task.cancelled() and not task.exception() and self.renderer is None:
                candidate = task.result()
                if hasattr(candidate, "close"):
                    self.renderer = candidate
        async with asyncio.timeout(30):
            await self._retire()

    async def _retire(self):
        if self.retirement_failed:
            raise RetirementFailed(self.error)
        close = getattr(self.renderer, "close", None)
        if close:
            self._native_closing = True
            try:
                await self._render_thread(close)
            except Exception as exc:
                self.retirement_failed = True
                self.error = "旧渲染器退出失败，已停止切换，请重启工作台。"
                raise RetirementFailed(self.error) from exc
        self._native_closing = False
        self.renderer = self.active_driver = None
        self.driver = ""

    @contextmanager
    def subscribe(self):
        if self.closed:
            raise RuntimeError("渲染器已关闭")
        q = asyncio.Queue(maxsize=1)
        self.clients.add(q)
        if self.packet and self.selected is self.drivers.resolve(self.settings().driver):
            q.put_nowait(self.packet)
        try:
            yield q
        finally:
            self.clients.discard(q)

    @staticmethod
    def offline_status():
        return dict(
            viewers=0,
            frames=0,
            replaced=0,
            render_ms=None,
            cache_hits=0,
            driver="",
            device=None,
            error="数字人服务未启用",
            retirement_failed=False,
            available=[],
            drivers={},
            configured="",
        )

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
            retirement_failed=self.retirement_failed,
            available=list(self.drivers.entries),
            drivers={key: value.label for key, value in self.drivers.entries.items()},
            configured=self.settings().driver,
        )

    def _publish(self, frame):
        self.packet = frame
        for client in self.clients:
            if client.full():
                self.skipped += 1
                client.get_nowait()
            client.put_nowait(frame)

    async def _change(self, look, driver):
        self.revision += 1
        self.last = None
        self.samples.clear()
        self._publish(Frame(self.revision, None, look.scale, None))
        await self._retire()
        if driver:
            self.renderer = await self._render_thread(driver.create)
            if self.renderer is None:
                raise RuntimeError("渲染驱动未返回实例")
            self.driver = driver.id
            self.active_driver = driver

    async def run(self):
        while True:
            interval = 1 / self.settings().fps if self.clients else 0.05
            await asyncio.sleep(
                max(0, interval - (monotonic() - self.used)) if self.clients else interval
            )
            async with self._renderer_lock:
                if self.retirement_failed:
                    continue
                if not self.clients:
                    if self.selected and monotonic() - self.used > 10:
                        self.selected = None
                        self.failed.clear()
                        try:
                            await self._change(self.settings(), None)
                        except RetirementFailed:
                            logging.getLogger(__name__).warning("renderer_retirement_failed")
                        self.packet = None
                    continue
                self.used = monotonic()
                look = self.settings()
                selected = self.drivers.resolve(look.driver)
                if self.selected is not selected:
                    self.selected = selected
                    self.failed.clear()
                    self.error = ""
                driver = self.drivers.resolve(look.driver, exclude=self.failed)
                try:
                    if self.active_driver is not driver:
                        await self._change(look, driver)
                    if (
                        not driver
                        or not self.renderer
                        or not self.clients
                        or self.drivers.resolve(look.driver, exclude=self.failed) is not driver
                    ):
                        continue
                    pose = self.performance.sample(look)
                    if self.last == (pose, look.scale):
                        continue
                    start = monotonic()
                    rendered = await self._render_thread(self.renderer.render, pose)
                    if (
                        self.drivers.resolve(self.settings().driver, exclude=self.failed)
                        is not driver
                    ):
                        continue
                    self.last = (pose, look.scale)
                    self.samples.append((monotonic() - start) * 1000)
                    self.sent += 1
                    self._publish(Frame(self.revision, driver.module, look.scale, rendered))
                except RetirementFailed:
                    logging.getLogger(__name__).warning("renderer_retirement_failed")
                except Exception as exc:
                    logging.getLogger(__name__).warning("renderer_failed %s", type(exc).__name__)
                    self.error = "渲染驱动不可用，请检查模型、依赖与素材。"
                    if driver is not None:
                        self.failed.add(driver)
                    try:
                        await self._change(look, None)
                    except RetirementFailed:
                        logging.getLogger(__name__).warning("renderer_retirement_failed")
