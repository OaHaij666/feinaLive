from dataclasses import dataclass, field
from datetime import datetime

from feina.avatar import Cue, Performance
from feina.avatar.stage import Stage
from feina.live import Session
from feina.playout import Playback
from feina.studio.screens import Screens
from feina.text import Generator
from feina.tools import Registry, Tool
from feina.tools.components import ComponentTools
from feina.tools.mcp import Connections
from feina.voice import Synthesizer

from .broadcast import Broadcast
from .library import Library
from .rehearsal import prepare
from .settings import Settings


@dataclass
class Studio:
    settings: Settings
    screens: Screens
    room: Session
    audio: Playback
    model: Generator
    speech: Synthesizer
    tools: Registry
    ui: ComponentTools
    mcp: Connections
    perf: Performance
    stage: Stage
    library: Library
    ports: dict
    broadcast: Broadcast = field(init=False)

    def __post_init__(self):
        self.broadcast = Broadcast(
            self.audio,
            lambda: self.speech.bind(),
            self.screens.require,
            self.screens.control,
            lambda: self.settings.store["voice"].prefetch,
        )

    def public(self, owner):
        return dict(
            owner=owner,
            values=self.screens.values.copy(),
            layout=self.settings.store["layout"].model_dump(),
            session=self.room.state(),
            playback=self.audio.state(),
            tracks=self.library.list(),
            screens=len(self.screens.players),
        )

    async def switch(self, room=None, expected=None):
        active = await self.room.switch(room, expected=expected)
        self.command("stop", 0)
        self.perf.play(None)
        self.screens.values.clear()
        return active

    def inject(self, sid, message):
        active = self.room.active
        if not active or active["id"] != sid or active["platform"] not in ("simulated", "douyin"):
            raise ValueError("当前场次不接受注入")
        return self.room.accept(sid, message)

    async def generate(self, text):
        request = prepare(self.settings.store["profile"], text, (), (), self.tools)
        return (await self.model.complete(request)).text

    def release(self):
        self.broadcast.stop()
        self.ui.detach()

    def command(self, action, volume):
        if action == "stop":
            self.broadcast.stop()
        else:
            self.audio.control(action, volume)

    async def speak(self, text, mood):
        return await self.broadcast.speak(text, mood)

    def internal(self):
        async def now(args):
            return {"local": datetime.now().astimezone().isoformat(timespec="seconds")}

        async def perform(args):
            cue = Cue.model_validate(args)
            self.perf.play(cue)
            return cue.model_dump()

        async def reset(args):
            self.perf.play(None)
            return {"reset": True}

        empty = {"type": "object", "additionalProperties": False}
        self.tools.replace("system", [Tool("time", "读取本机时间", empty, now)])
        self.tools.replace(
            "avatar",
            [
                Tool("perform", "临时表情与动作", Cue.model_json_schema(), perform),
                Tool("reset", "结束临时动作", empty, reset),
            ],
        )
