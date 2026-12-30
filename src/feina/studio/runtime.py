"""The three HTTP/WS roles share this view, never a cache of service instances."""

from contextlib import contextmanager

from feina.avatar import Performance
from feina.avatar.stage import Stage
from feina.config import Store
from feina.contracts.memory import Memory
from feina.contracts.show import Director
from feina.contracts.tools import ToolCalls
from feina.embedding import Embedder
from feina.live import Session
from feina.playout import Playback
from feina.text import Generator
from feina.tools import Registry, Rules
from feina.tools.components import ComponentTools
from feina.tools.mcp import Connections
from feina.voice import Synthesizer

from .broadcast import Broadcast
from .library import Library
from .rehearsal import prepare
from .schema import Layout, Profile
from .screens import Screens
from .services import Service, View
from .settings import Settings
from .video import GameVideo


class Studio(View):
    sections = {"profile": Profile}
    screens = Service(Screens)
    room = Service(Session)
    audio = Service(Playback)
    model = Service(Generator)
    embedding = Service(Embedder)
    speech = Service(Synthesizer)
    tools = Service(Registry)
    calls = Service(ToolCalls)
    ui = Service(ComponentTools)
    mcp = Service(Connections)
    perf = Service(Performance)
    stage = Service(Stage)
    library = Service(Library)
    broadcast = Service(Broadcast)
    director = Service(Director)
    memory = Service(Memory)

    def __init__(self, lookup, ports, catalogs, list_voices):
        super().__init__(lookup)
        self.ports = ports
        self.settings = Settings(lookup, catalogs, list_voices)

    def playback(self):
        audio = self.optional(Playback)
        return audio.state() if audio else Playback.idle_state()

    def queue(self):
        broadcast = self.optional(Broadcast)
        return (
            broadcast.state() if broadcast else dict(items=[], preparing=None, ready=None, error="")
        )

    def tracks(self):
        library = self.optional(Library)
        return library.list() if library else []

    def state(self):
        room = self.optional(Session)
        screens = self.optional(Screens)
        stage = self.optional(Stage)
        mcp = self.optional(Connections)
        tools = self.optional(Registry)
        director = self.optional(Director)
        video = self.optional(GameVideo)
        return dict(
            game_sources=video.describe() if video else {},
            ports=self.ports,
            session=room.active if room else None,
            platforms=list(room.platforms) if room else [],
            live_platforms=room.describe() if room else [],
            screens=len(screens.players) if screens else 0,
            playback=self.playback(),
            queue=self.queue(),
            avatar=stage.status() if stage else Stage.offline_status(),
            mcp=mcp.snapshot() if mcp else {},
            tools=tools.describe(include_restricted=True) if tools else [],
            execution=tools.status()
            if tools
            else dict(active={}, recent=[], groups={}, rules=Rules().model_dump()),
            tracks=self.tracks(),
            scene=director.snapshot() if director else {"run": None, "activities": {}, "lines": []},
        )

    def public(self, owner):
        room = self.optional(Session)
        store = self.optional(Store)
        return dict(
            owner=owner,
            portrait_port=self.ports["portrait"],
            values=self.screens.values.copy(),
            layout=store["layout"].model_dump() if store else Layout().model_dump(),
            session=room.state() if room else dict(room=None, history=[], counts={}),
            playback=self.playback(),
            tracks=self.tracks(),
            screens=len(self.screens.players),
        )

    async def switch(self, room=None, expected=None):
        session = self.room
        return await session.switch(room, expected=expected, prepare=self._prepare_room)

    async def _prepare_room(self, retiring):
        try:
            if retiring and (director := self.optional(Director)):
                await director.stop()
        except Exception as exc:
            raise ValueError("直播活动清理失败，已断开场次，请重试") from exc
        finally:
            self._reset_scene()

    def _reset_scene(self):
        self.release()
        if perf := self.optional(Performance):
            perf.play(None)
        if screens := self.optional(Screens):
            screens.cast("line", {"text": ""})
            screens.values.clear()

    @contextmanager
    def service_changes(self):
        """Reconcile already-connected pages after the operator changes providers."""
        previous = self.optional(Session)
        had_room = previous is not None and previous.active is not None
        store, library = self.optional(Store), self.optional(Library)
        yield
        if had_room and previous is not self.optional(Session):
            self._reset_scene()
        screens = self.optional(Screens)
        if screens is None:
            return
        current = self.optional(Store)
        if current and current is not store:
            layout = current["layout"]
            screens.prune({item.key for item in layout.items or []})
            screens.cast("layout", layout.model_dump())
        if library is not self.optional(Library):
            screens.cast("tracks", self.tracks())

    def inject(self, sid, message):
        return self.room.inject(sid, message)

    def relay(self, sid, connected):
        self.room.relay(sid, connected)

    async def generate(self, text):
        request = prepare(self.settings.store["profile"], text, (), (), None)
        return (await self.model.complete(request)).text

    def register(self, items):
        if ui := self.optional(ComponentTools):
            ui.register(items)
        else:
            ComponentTools.validate(items)
        self.screens.declarations = tuple(items)

    def release(self):
        if broadcast := self.optional(Broadcast):
            broadcast.stop()
        elif audio := self.optional(Playback):
            audio.stop()

    def command(self, action, volume):
        if action == "stop":
            self.release()
        else:
            self.audio.control(action, volume)

    async def speak(self, text, mood):
        self.speech.validate_text(text)
        return await self.broadcast.speak(text, mood)
