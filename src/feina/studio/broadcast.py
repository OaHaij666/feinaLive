"""Sequence synthesis at the application boundary. Playback owns the audio clock."""

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from uuid import uuid4

from feina.playout import Playback

type Synthesize = Callable[[str], Awaitable[tuple[bytes, str]]]


@dataclass(frozen=True)
class Line:
    text: str
    mood: str
    synthesize: Synthesize = field(repr=False)
    id: str = field(default_factory=lambda: uuid4().hex)


class Broadcast:
    limit = 20

    def __init__(self, audio: Playback, bind: Callable[[], Synthesize], require_player, publish):
        self.audio = audio
        self.bind = bind
        self.require_player = require_player
        self.publish = publish
        self.pending: list[Line] = []
        self.task: asyncio.Task | None = None
        self.workers: set[asyncio.Task] = set()
        self.preparing: Line | None = None
        self.error = ""
        self.audio.on_terminal = self._terminal

    def state(self):
        return dict(
            items=[dict(id=line.id, text=line.text[:64], mood=line.mood) for line in self.pending],
            preparing=self.preparing.id if self.preparing else None,
            error=self.error,
        )

    def _notify(self):
        self.publish("queue", self.state())

    def _terminal(self, phase):
        if phase == "failed":
            self.error = "上一句播放失败或超时"
        self._advance()

    def _advance(self):
        if self.pending and self.task is None and self.audio.clip is None:
            self._launch(self.pending[0], queued=True)
        self._notify()

    def _launch(self, line, queued):
        self.preparing = line
        task = asyncio.create_task(self._prepare(line, queued))
        self.task = task
        self.workers.add(task)
        task.add_done_callback(self.workers.discard)
        return task

    async def _prepare(self, line, queued):
        try:
            async with asyncio.timeout(80):
                data, mime = await line.synthesize(line.text)
            # A cancelled provider may still finish an in-flight native operation.
            if self.task is not asyncio.current_task():
                return None
            self.require_player()
            return self.audio.start(line.text, data, mime, line.mood, utterance_id=line.id)
        except Exception:
            if not queued:
                raise
            if self.task is asyncio.current_task():
                self.error = f"已跳过合成失败的播报「{line.text[:20]}」"
        finally:
            if self.task is asyncio.current_task():
                if queued:
                    self.pending.pop(0)
                self.preparing = self.task = None
                self._advance()

    def _cancel(self):
        if self.task:
            self.task.cancel()
            self.task = self.preparing = None

    async def speak(self, text, mood):
        self.require_player()
        self._cancel()
        self.error = ""
        task = self._launch(Line(text, mood, self.bind()), queued=False)
        self._notify()
        try:
            result = await task
        except asyncio.CancelledError:
            if asyncio.current_task().cancelling():
                if self.task is task:
                    self._cancel()
                    self._advance()
                raise
            result = None
        if result is None:
            raise ValueError("送播已取消或主播放器已断开")
        return result

    def enqueue(self, text, mood):
        self.require_player()
        if len(self.pending) >= self.limit:
            raise ValueError("播报队列已满")
        line = Line(text, mood, self.bind())
        self.pending.append(line)
        self.error = ""
        self._advance()
        return line.id

    def remove(self, identifier):
        line = next((item for item in self.pending if item.id == identifier), None)
        if not line:
            raise ValueError("该条播报已离开队列")
        if line is self.preparing:
            self._cancel()
        self.pending.remove(line)
        self._advance()

    def stop(self):
        self._cancel()
        self.pending.clear()
        self.error = ""
        self.audio.stop()
        self._notify()

    async def close(self):
        self.stop()
        await asyncio.gather(*self.workers, return_exceptions=True)
