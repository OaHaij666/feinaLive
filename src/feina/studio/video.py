import asyncio
from contextlib import contextmanager
from dataclasses import dataclass

MAX_FRAME = 512 * 1024


@dataclass(frozen=True, slots=True)
class VideoSource:
    id: str
    label: str


class GameVideo:
    """One publisher and a bounded latest-frame slot per viewer of each source."""

    def __init__(self):
        self.sources = {"desktop": VideoSource("desktop", "本机窗口采集")}
        self.streams = {key: Feed() for key in self.sources}

    def describe(self):
        return {item.id: item.label for item in self.sources.values()}

    def close(self):
        for feed in self.streams.values():
            feed.close()


class Feed:
    def __init__(self):
        self.writer = None
        self.last = {"status": "waiting"}
        self.viewers = set()
        self.closed = False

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
            yield send
        finally:
            if self.writer is token:
                self.writer = None
                self._send({"status": "offline"})

    def close(self):
        self.closed = True
        self.writer = None
        self._send(None)
