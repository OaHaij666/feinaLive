from dataclasses import asdict, dataclass
from time import monotonic
from typing import Literal, Protocol

from pydantic import Field

from feina.config import Record

Mood = Literal["neutral", "happy", "thinking", "shy", "confused", "surprised"]
Gesture = Literal["none", "nod", "shake", "wink", "tilt"]


class Cue(Record):
    mood: Mood = "neutral"
    gesture: Gesture = "none"
    duration: float = Field(default=3, ge=0.4, le=20)
    intensity: float = Field(default=0.9, ge=0.1, le=1)


class Appearance(Record):
    fps: int = Field(default=40, ge=15, le=60)
    driver: str = Field(default="tha", pattern="^[a-z][a-z0-9_-]{0,31}$")
    rest: Mood = "neutral"
    blink: bool = True
    scale: float = Field(default=1, ge=0.5, le=1.7)


@dataclass(frozen=True)
class Pose:
    mouth: float
    blink: float
    mood: str
    gesture: str
    weight: float
    progress: float


class Renderer(Protocol):
    def render(self, pose: Pose) -> bytes | dict: ...


class Performance:
    def __init__(self, clock=monotonic):
        self.clock = clock
        self.start = clock()
        self.cue = None
        self.level = 0
        self.mood = None

    def speak(self, level, mood):
        self.level = level
        self.mood = mood

    def play(self, cue):
        self.cue = cue
        self.start = self.clock()

    def sample(self, appearance):
        t = self.clock()
        blink = max(0, 1 - abs(t % 4.3 - 2) / 0.12) if appearance.blink else 0
        if self.cue:
            age = t - self.start
            c = self.cue
            if age < c.duration:
                return Pose(
                    self.level,
                    blink,
                    c.mood,
                    c.gesture,
                    c.intensity * min(1, age / 0.15, (c.duration - age) / 0.22),
                    age / c.duration,
                )
            self.cue = None
        return Pose(self.level, blink, self.mood or appearance.rest, "none", 1, 0)


class Puppet:
    def render(self, pose: Pose) -> dict:
        return {"pose": asdict(pose)}
