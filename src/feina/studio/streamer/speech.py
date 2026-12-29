"""Only player evidence enters recent dialogue. Unconfirmed lines remain drafts."""

import sqlite3
from collections import deque
from time import time

from .journal import uid


class Speech:
    def __init__(self, team):
        self.team = team
        self.screens = team.director.screens
        self.lines = {}
        self.recent = deque(maxlen=24)
        self.candidate = None

    def valid(self, line):
        t = self.team
        return (
            t.active("social")
            and line["epoch"] == self.screens.epoch
            and time() < line["until"]
            and line["goal"] == t.goals.revision
            and (line["world"] is None or line["world_id"] == t.world.get("world_id"))
            and (line["world"] is None or line["world"] == t.world.get("revision"))
        )

    def offer(self, text, mood, *, world=None, promise="", ttl=12, trace=""):
        t = self.team
        if (
            not t.active("social")
            or not text
            or (
                self.recent
                and self.recent[0]["text"] == text
                and time() - self.recent[0]["at"] < 10
            )
        ):
            return
        if self.candidate:
            self.discard(self.candidate)
        line = dict(
            text=text[:500],
            mood=mood,
            epoch=self.screens.epoch,
            until=time() + ttl,
            goal=t.goals.revision,
            world=world,
            world_id=t.world.get("world_id"),
            promise=promise,
            at=time(),
            trace=trace or uid(),
            phase="drafted",
        )
        if not self.valid(line):
            t.bus.log("social", "topic_expired")
            return
        t.director.record("social", line["text"])
        self.recent.appendleft(line)
        broadcast = t.director.broadcast
        if t.options.speak and broadcast:
            try:
                key = broadcast.enqueue(
                    line["text"], mood, valid=lambda: self.valid(line), receipt=self.receipt
                )
                t.run.spoken.add(key)
                self.candidate = key
                line.update(id=key, phase="queued")
                self.lines[key] = line
                return
            except (ValueError, RuntimeError):
                t.bus.log("social", "tts_unavailable")
        self.caption(line)

    def caption(self, line):
        if not self.valid(line):
            return
        key = line.get("id") or uid()
        self.lines[key] = line
        self.candidate = key
        playback = self.team.director.broadcast
        if playback and playback.audio.clip:
            line.update(id=key, phase="caption_waiting")
            return
        # The overlay acknowledges the last 35-character segment after it is rendered.
        last_segment = (len(line["text"]) - 1) // 35
        line.update(
            id=key,
            phase="caption_pending",
            until=max(line["until"], time() + last_segment * 5.075 + 3),
        )
        self.screens.cast("line", dict(id=key, text=line["text"], epoch=line["epoch"]))

    def shown(self, key, epoch):
        line = self.lines.get(key)
        if (
            line
            and line["phase"] == "caption_pending"
            and epoch == line["epoch"] == self.screens.epoch
            and self.screens.owner
            and self.valid(line)
        ):
            self.receipt(key, "caption_shown", 0)

    def receipt(self, key, phase, position):
        t = self.team
        line = self.lines.get(key)
        if not line:
            return
        if key == self.candidate:
            self.candidate = None
        if phase == "started":
            line["phase"] = phase
            return
        was_started = line["phase"] == "started"
        self.lines.pop(key, None)
        t.run.spoken.discard(key)
        if t.run.closing or line["epoch"] != self.screens.epoch:
            phase = "unknown"
        if phase == "played" and not was_started:
            phase = "unknown"
        if was_started and phase not in ("played", "caption_shown"):
            phase = "partial"
        line.update(phase=phase, position=position)
        t.bus.log("social", phase, line["trace"], key)
        if phase == "failed" and self.valid(line) and not self.candidate:
            self.caption(line)
        elif phase in ("played", "caption_shown"):
            try:
                with t.db.atomic():
                    t.db.put(
                        t.run.id,
                        "utterance",
                        key,
                        dict(
                            phase=phase, epoch=line["epoch"], trace=line["trace"], position=position
                        ),
                        0,
                    )
                    if line["promise"]:
                        t.goals.confirmed(line["promise"], key)
            except (sqlite3.Error, ValueError):
                t.run.error = "播出回执未能保存，请检查本机存储。"
                t.bus.log("social", "receipt_failed", line["trace"], key)
                return
            t.memory.heard.append(line["text"])

    def discard(self, key):
        if key in self.team.run.spoken and self.team.director.broadcast:
            self.team.director.broadcast.retract({key})
        if key in self.lines:
            self.receipt(key, "withdrawn", 0)

    def tick(self):
        key = self.candidate
        if key and not self.valid(self.lines[key]):
            caption = self.lines[key]["phase"] == "caption_pending"
            self.discard(key)
            if caption:
                self.screens.cast("line", {"text": ""})
        elif key and self.lines[key]["phase"] == "caption_waiting":
            self.caption(self.lines[key])

    def disconnect(self):
        for key in tuple(self.lines):
            self.receipt(key, "unknown", 0)

    def withdraw(self):
        for key in tuple(self.lines):
            self.discard(key)
        self.screens.cast("line", {"text": ""})
