"""Sequence synthesis at the application boundary. Playback owns the audio clock."""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from uuid import uuid4

from feina.playout import Buffer, Playback
from feina.voice import Audio, media_type
from feina.voice.audio import describe

type Synthesize = Callable[[str], Awaitable[Audio]]


@dataclass(frozen=True)
class Line:
    text: str
    mood: str
    synthesize: Synthesize = field(repr=False)
    id: str = field(default_factory=lambda: uuid4().hex)
    valid: Callable | None = field(default=None, repr=False)
    receipt: Callable | None = field(default=None, repr=False)

    def finish(self, phase):
        if self.receipt:
            self.receipt(self.id, phase, 0)


class Broadcast:
    limit = 20

    def __init__(
        self,
        audio: Playback,
        bind: Callable[[], Synthesize],
        require_player,
        publish,
        prefetch=lambda: False,
    ):
        self.audio = audio
        self.bind = bind
        self.require_player = require_player
        self.publish = publish
        self.prefetch = prefetch
        self.ready = None
        self.pending: list[Line] = []
        self.task: asyncio.Task | None = None
        self.workers: set[asyncio.Task] = set()
        self.preparing: Line | None = None
        self.error = ""
        self._unbind_terminal = self.audio.bind_terminal(self._terminal)
        self.closed = False

    def state(self):
        return dict(
            items=[dict(id=line.id, text=line.text[:64], mood=line.mood) for line in self.pending],
            preparing=self.preparing.id if self.preparing else None,
            error=self.error,
            ready=self.ready[0].id if self.ready else None,
        )

    def _notify(self):
        self.publish("queue", self.state())

    def _terminal(self, phase):
        if phase == "failed":
            self.error = "上一句播放失败或超时"
        self._advance()

    def _play(self, line, data, mime):
        if line.valid and not line.valid():
            if isinstance(data, Buffer):
                data.close()
            line.finish("withdrawn")
            return None
        return self.audio.start(
            line.text,
            data,
            mime,
            line.mood,
            utterance_id=line.id,
            **({"receipt": line.receipt} if line.receipt else {}),
        )

    def _advance(self):
        if self.ready and self.audio.clip is None and not self.task:
            line, data, mime = self.ready
            self.ready = None
            self.pending.pop(0)
            if isinstance(data, Buffer) and data.failed:
                line.finish("failed")
                self.error = "预合成音频中断，已跳过"
            else:
                self._play(line, data, mime)
        if (
            self.pending
            and self.task is None
            and self.ready is None
            and (self.audio.clip is None or self.prefetch())
        ):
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
        buffer = None
        try:
            async with asyncio.timeout(80):
                result = await line.synthesize(line.text)
                if isinstance(result, tuple):
                    data, mime = result
                else:
                    buffer = data = Buffer()
                    buffer.worker = asyncio.create_task(
                        buffer.pump(result, self.audio.stream_failed)
                    )
                    self.workers.add(buffer.worker)
                    buffer.worker.add_done_callback(self.workers.discard)
                    await buffer.ready()
                    mime = media_type(buffer.data[:12])
                    if mime == "audio/wav":
                        # Browser decoding of an open-ended WAV response is inconsistent.
                        await buffer.worker
                        if buffer.failed:
                            raise ValueError("音频流已中断")
                        data = bytes(buffer.data)
                        describe(data)
            # A cancelled provider may still finish an in-flight native operation.
            if self.task is not asyncio.current_task():
                return None
            self.require_player()
            if queued and self.audio.clip:
                self.ready = (line, data, mime)
                buffer = None
                return line.id
            identifier = self._play(line, data, mime)
            buffer = None
            return identifier
        except Exception as exc:
            logging.getLogger(__name__).warning("speech_failed %s", type(exc).__name__)
            if not queued:
                raise
            if self.task is asyncio.current_task():
                line.finish("failed")
                self.error = f"已跳过合成失败的播报「{line.text[:20]}」"
        finally:
            if buffer:
                buffer.close()
            if self.task is asyncio.current_task():
                if queued and not self.ready:
                    self.pending.pop(0)
                self.preparing = self.task = None
                self._advance()

    def _cancel(self):
        if self.task:
            self.task.cancel()
            self.task = self.preparing = None

    async def speak(self, text, mood):
        if self.closed:
            raise RuntimeError("播报队列已关闭")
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

    def enqueue(self, text, mood, *, valid=None, receipt=None):
        if self.closed:
            raise RuntimeError("播报队列已关闭")
        self.require_player()
        if len(self.pending) >= self.limit:
            raise ValueError("播报队列已满")
        line = Line(text, mood, self.bind(), valid=valid, receipt=receipt)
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
        if self.ready and self.ready[0] is line:
            self._discard_ready()
        line.finish("withdrawn")
        self.pending.remove(line)
        self._advance()

    def retract(self, identifiers: set[str]):
        """Withdraw only this producer's lines, leaving manual speech intact."""
        # Receipt callbacks may remove their own IDs from the producer's set.
        identifiers = set(identifiers)
        if self.preparing and self.preparing.id in identifiers:
            self._cancel()
        if self.ready and self.ready[0].id in identifiers:
            self._discard_ready()
        for line in self.pending:
            if line.id in identifiers:
                line.finish("withdrawn")
        self.pending[:] = [line for line in self.pending if line.id not in identifiers]
        if self.audio.clip and self.audio.clip.id in identifiers:
            self.audio.stop()
        self._advance()

    def _discard_ready(self):
        if self.ready and isinstance(self.ready[1], Buffer):
            self.ready[1].close()
        self.ready = None

    def stop(self):
        self._cancel()
        self._discard_ready()
        for line in self.pending:
            line.finish("withdrawn")
        self.pending.clear()
        self.error = ""
        self.audio.stop()
        self._notify()

    async def close(self):
        self.closed = True
        self._unbind_terminal()
        self.stop()
        if self.workers:
            _, pending = await asyncio.wait(self.workers, timeout=81)
            if pending:
                raise RuntimeError("播报任务未退出")
