import asyncio
import re
from contextlib import contextmanager
from dataclasses import dataclass

MAX_FRAME = 512 * 1024


@dataclass(frozen=True, slots=True)
class VideoSource:
    id: str
    label: str
    browser_capture: bool = False


class GameVideo:
    """One publisher and a bounded latest-frame slot per viewer of each source."""

    def __init__(self):
        self._sources = {}
        self._closed = False

    def register(self, source: VideoSource):
        if (
            self._closed
            or source.id in self._sources
            or not re.fullmatch(r"[a-z][a-z0-9_-]{0,31}", source.id)
        ):
            raise ValueError("画面源 ID 无效或已注册")
        feed = Feed()
        entry = (source, feed)
        self._sources[source.id] = entry

        def remove():
            if self._sources.get(source.id) is entry:
                del self._sources[source.id]
                feed.close()

        return remove

    def describe(self):
        return {key: source.label for key, (source, _) in self._sources.items()}

    def capture_sources(self):
        return {
            key: source.label
            for key, (source, _) in self._sources.items()
            if source.browser_capture
        }

    def subscribe(self, source):
        return self._sources[source][1].subscribe()

    def publish(self, source, *, browser=False):
        info, feed = self._sources[source]
        if browser and not info.browser_capture:
            raise KeyError(source)
        return feed.publish()

    def close(self):
        self._closed = True
        for _, feed in self._sources.values():
            feed.close()
        self._sources.clear()


class Feed:
    def __init__(self):
        self.writer = None
        self.last = {"status": "waiting"}
        self.viewers = set()
        self.closed = False
        self.stopped = asyncio.Event()

    def _send(self, value):
        self.last = value
        for viewer in self.viewers:
            if viewer.full():
                viewer.get_nowait()
            viewer.put_nowait(value)

    @contextmanager
    def subscribe(self):
        queue = asyncio.Queue(maxsize=1)
        self.viewers.add(queue)
        queue.put_nowait(None if self.closed else self.last)
        try:
            yield queue
        finally:
            self.viewers.discard(queue)

    @contextmanager
    def publish(self):
        if self.closed or self.writer is not None:
            raise ValueError("该画面源已有采集窗口")
        token = self.writer = object()

        def send(data):
            if self.writer is not token:
                raise ValueError("采集已结束")
            if (
                not 4 <= len(data) <= MAX_FRAME
                or not data.startswith(b"\xff\xd8")
                or not data.endswith(b"\xff\xd9")
            ):
                raise ValueError("需要有效的 JPEG 帧")
            self._send(data)

        try:
            yield send, self.stopped
        finally:
            if self.writer is token:
                self.writer = None
                self._send({"status": "offline"})

    def close(self):
        self.closed = True
        self.writer = None
        self.stopped.set()
        self._send(None)
