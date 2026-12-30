from dataclasses import dataclass
from time import monotonic
from uuid import uuid4

from .buffer import Buffer


@dataclass(frozen=True)
class Clip:
    id: str
    text: str
    audio: bytes | Buffer
    mime: str
    mood: str


class Playback:
    """The player owns the clock. A transport command alone never opens the mouth."""

    def __init__(self, publish, command, perform=None, clock=monotonic):
        self._terminal_handler = None
        self.receipt = None
        self.publish = publish
        self.command = command
        self.perform = perform or self._silent
        self.clock = clock
        self.clip = None
        self.phase = "idle"
        self.position = 0
        self.sequence = -1
        self.updated = 0
        self.volume = 0.85
        self.level = 0
        self.duration = 0
        self.caption = ""

    @staticmethod
    def _silent(level, mood):
        pass

    def connect(self, perform):
        self.perform = perform
        if self.clip and self.phase == "playing":
            perform(self.level, self.clip.mood)

        def disconnect():
            if self.perform is perform:
                self.perform = self._silent
                perform(0, None)

        return disconnect

    @staticmethod
    def idle_state():
        return dict(
            id=None,
            text="",
            phase="idle",
            position=0,
            volume=0.85,
            duration=0,
            mime=None,
            streaming=False,
        )

    def state(self):
        return dict(
            id=self.clip.id if self.clip else None,
            text=self.caption,
            phase=self.phase,
            position=self.position,
            volume=self.volume,
            duration=self.duration,
            mime=self.clip.mime if self.clip else None,
            streaming=bool(self.clip and isinstance(self.clip.audio, Buffer)),
        )

    def notify(self):
        self.publish("playback", self.state())

    def start(self, text, audio, mime, mood, *, utterance_id=None, receipt=None):
        self.stop()
        self.receipt = receipt
        self.clip = Clip(utterance_id or uuid4().hex, text, audio, mime, mood)
        self.caption = text[:36]
        self.phase = "loading"
        self.updated = self.clock()
        self.notify()
        self.command("play", self.state())
        return self.clip.id

    def stop(self, phase="idle", *, outcome="withdrawn"):
        receipt, self.receipt = self.receipt, None
        if receipt and self.clip:
            receipt(self.clip.id, outcome, self.position)
        if self.clip:
            if isinstance(self.clip.audio, Buffer):
                self.clip.audio.close()
            self.command("stop", {"id": self.clip.id})
        self.clip = None
        self.caption = ""
        self.duration = 0
        self.phase = phase
        self.sequence = -1
        self.position = 0
        self.level = 0
        self.perform(0, None)
        self.notify()

    def stream_failed(self, buffer):
        if self.clip and self.clip.audio is buffer:
            self._terminal("failed")

    @property
    def on_terminal(self):
        return self._terminal_handler[0] if self._terminal_handler else None

    def bind_terminal(self, handler):
        if self._terminal_handler is not None:
            raise RuntimeError("播放器已有终止回调")
        binding = (handler,)
        self._terminal_handler = binding

        def remove():
            if self._terminal_handler is binding:
                self._terminal_handler = None

        return remove

    def _terminal(self, phase):
        self.stop(phase, outcome="played" if phase == "idle" else "failed")
        if self.on_terminal:
            self.on_terminal(phase)

    def control(self, action, volume):
        if action == "volume":
            self.volume = volume
            self.publish("playback", {**self.state(), "volume_only": True})
            return
        if action == "stop":
            return self.stop()
        if not self.clip or self.phase != ("playing" if action == "pause" else "paused"):
            raise ValueError("当前状态不支持此操作")
        self.command(action, {"id": self.clip.id})

    def report(self, id, sequence, phase, position, level, duration=0):
        if (
            not self.clip
            or id != self.clip.id
            or sequence <= self.sequence
            or position < self.position - 0.05
        ):
            return
        self.sequence = sequence
        self.updated = self.clock()
        if phase in ("ended", "failed"):
            self.position = position
            return self._terminal("idle" if phase == "ended" else "failed")
        if self.receipt and phase == "playing" and self.phase != "playing":
            self.receipt(id, "started", position)
        changed = phase != self.phase
        self.phase = phase
        self.position = position
        self.level = level if phase == "playing" else 0
        self.perform(self.level, self.clip.mood if phase == "playing" else None)
        # Approximate pagination only when the provider supplies no word timing.
        self.duration = duration or self.duration
        part = self.clip.audio.caption(position) if isinstance(self.clip.audio, Buffer) else None
        if part:
            changed = changed or part != self.caption
            self.caption = part
        elif len(self.clip.text) > 36 and (
            self.duration > 0 or isinstance(self.clip.audio, Buffer)
        ):
            chunks = (len(self.clip.text) + 35) // 36
            # Open-ended MP3 has no browser duration until EOF. Estimate from elapsed playback.
            index = int(position / self.duration * chunks) if self.duration else int(position / 5.5)
            index = min(chunks - 1, index)
            part = self.clip.text[index * 36 : (index + 1) * 36]
            changed = changed or self.caption != part
            self.caption = part
        if changed:
            self.notify()

    def expire(self):
        elapsed = self.clock() - self.updated
        if self.clip and self.phase != "paused":
            if elapsed > 15:
                self._terminal("failed")
            elif elapsed > 0.35 and self.level:
                self.level = 0
                self.perform(0, None)
