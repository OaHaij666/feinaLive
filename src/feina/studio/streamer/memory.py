"""Per-role views. Never put private records into the common live feed."""

import hashlib
import re
from collections import OrderedDict, deque
from time import time

from .journal import encode, uid


class Episodes:
    @staticmethod
    def learn(memory, source, text):
        memory.store.remember(memory.owner, "episode", "self", text, source)

    @staticmethod
    def recall(memory):
        return [x["value"] for x in memory.store.recall(memory.owner, "episode", "self", 5)]


class Relations:
    @staticmethod
    def subject(memory, room, raw):
        if not raw or raw in ("0", "-1") or not room:
            return ""
        key = "\0".join((memory.owner, room["platform"], room["room"], raw))
        return hashlib.blake2b(
            key.encode(), key=memory.store.salt.encode(), digest_size=16
        ).hexdigest()

    @staticmethod
    def observe(memory, item, subject):
        # Record only explicit short preferred names, never raw messages.
        if not subject or subject in memory.forgotten:
            return
        match = re.fullmatch(
            r"(?:以后)?(?:请)?叫我([\u4e00-\u9fffA-Za-z]{1,10})[。！! ]*", item["text"]
        )
        if match:
            memory.store.remember(memory.owner, "address", subject, match[1], "preferred-name")


class WorldNotes:
    @staticmethod
    def observe(memory, world):
        key = memory.team.options.world_key
        if (
            not key
            or not isinstance(world.get("routes"), dict)
            or not isinstance(world.get("location"), str)
        ):
            return
        location = world["location"][:60]
        routes = {
            str(k)[:50]: v for k, v in list(world["routes"].items())[:10] if type(v) in (float, int)
        }
        if routes:
            memory.store.remember(
                memory.owner,
                "map",
                "world:" + key,
                encode(dict(location=location, routes=routes)),
                location,
            )

    @staticmethod
    def recall(memory):
        key = memory.team.options.world_key
        if not key:
            return []
        return [x["value"] for x in memory.store.recall(memory.owner, "map", "world:" + key, 3)]


class Reflection:
    @staticmethod
    def summarize(memory):
        rows = memory.store.recall(memory.owner, "episode", "self", 5)
        if len(rows) < 2:
            return ""
        from collections import Counter

        repeated = Counter(x["value"] for x in rows).most_common(1)[0]
        if repeated[1] < 2:
            return ""
        return f"最近 {len(rows)} 场中有 {repeated[1]} 次相同结果「{repeated[0][:90]}」。可以考虑改变限制或路线。"


class ViewMemory:
    def __init__(self, team):
        self.team = team
        self.store = team.db
        self.components = team.catalog.parts
        self.owner = team.catalog.owner(team.options)
        self.heard = deque(maxlen=6)
        self.chat = OrderedDict()
        self.forgotten = set()
        self.version = 0
        self.world = deque(maxlen=4)
        self.mood = ("neutral", 0)

    def observe(self, item, room):
        if item["kind"] != "chat" or not self.team.options.audience_memory:
            return
        if relations := self.components.get("relations"):
            subject = relations.subject(self, room, item.get("subject_id", ""))
            if subject:
                relations.observe(self, item, subject)
                self.chat[item["session"] + ":" + item["id"]] = subject
                while len(self.chat) > 128:
                    self.chat.popitem(last=False)

    def contact(self, signal_id):
        if "relations" in self.components and (subject := self.chat.get(signal_id)):
            rows = self.store.recall(self.owner, "address", subject, 1)
            return rows[0]["value"] if rows else ""
        return ""

    def episode(self, text):
        if self.team.options.episodes and (episodes := self.components.get("episodes")):
            episodes.learn(self, uid(), text)

    def map_observation(self, world):
        if self.team.options.episodes and (notes := self.components.get("world-notes")):
            notes.observe(self, world)

    def context(self, role):
        if role == "focus":
            notes = self.components.get("world-notes")
            return {
                "recent_actions": list(self.world),
                "past_map_hints": notes.recall(self)
                if notes and self.team.options.episodes
                else [],
            }
        if role == "task":
            return {}
        profile = self.team.director.store["profile"]
        info = {
            "name": profile.name,
            "personality": profile.prompt,
            "notes": self.team.director.memory.recall(profile.name)
            if self.team.director.memory
            else "",
            "promises": self.team.goals.outstanding()[:8],
            "mood": self.mood[0] if time() < self.mood[1] else "neutral",
        }
        if role == "social":
            info["confirmed_lines"] = list(self.heard)
        elif self.team.options.episodes and (episodes := self.components.get("episodes")):
            info["episodes"] = episodes.recall(self)
            if reflection := self.components.get("reflection"):
                info["review"] = reflection.summarize(self)
        return info

    def forget(self, subject, deleted=True):
        self.version += 1
        if deleted:
            self.forgotten.add(subject)
        self.heard.clear()
        self.chat.clear()
        self.team.voice.withdraw()
