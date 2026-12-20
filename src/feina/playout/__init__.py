from dataclasses import dataclass
from time import monotonic
from uuid import uuid4


@dataclass(frozen=True)
class Clip:
    id: str
    text: str
    audio: bytes
    mime: str
    mood: str


class Playback:
    """The player owns the clock. A transport command alone never opens the mouth."""

    def __init__(self, publish, command, perform, clock=monotonic):
        self.on_terminal = None
        self.publish = publish
        self.command = command
        self.perform = perform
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

    def state(self):
        return dict(
            id=self.clip.id if self.clip else None,
            text=self.caption,
            phase=self.phase,
            position=self.position,
            volume=self.volume,
        )

    def notify(self):
        self.publish("playback", self.state())

    def start(self, text, audio, mime, mood, *, utterance_id=None):
        self.stop()
        self.clip = Clip(utterance_id or uuid4().hex, text, audio, mime, mood)
        self.caption = text[:36]
        self.phase = "loading"
        self.updated = self.clock()
        self.notify()
        self.command("play", self.state())
        return self.clip.id

    def stop(self, phase="idle"):
        if self.clip:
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

    def _terminal(self, phase):
        self.stop(phase)
        if self.on_terminal:
            self.on_terminal(phase)

    def control(self, action, volume):
        if action == "volume":
            self.volume = volume
            self.notify()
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
            return self._terminal("idle" if phase == "ended" else "failed")
        changed = phase != self.phase
        self.phase = phase
        self.position = position
        self.level = level if phase == "playing" else 0
        self.perform(self.level, self.clip.mood if phase == "playing" else None)
        # Approximate pagination only when the provider supplies no word timing.
        if duration > 0 and len(self.clip.text) > 36:
            self.duration = duration
            chunks = (len(self.clip.text) + 35) // 36
            index = min(chunks - 1, int(position / duration * chunks))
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
