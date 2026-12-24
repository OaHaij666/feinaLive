"""The three HTTP/WS roles share this view, never a cache of service instances."""

from contextlib import contextmanager

from feina.avatar import Performance
from feina.avatar.stage import Stage
from feina.config import Store
from feina.contracts.show import Director
from feina.contracts.tools import ToolCalls
from feina.live import Session
from feina.playout import Playback
from feina.studio.roles import Options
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


class Studio(View):
    sections = {"profile": Profile}
    screens = Service(Screens)
    room = Service(Session)
    audio = Service(Playback)
    model = Service(Generator)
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
        return dict(
            ports=self.ports,
            session=room.active if room else None,
            platforms=list(room.platforms) if room else [],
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
            values=self.screens.values.copy(),
            layout=store["layout"].model_dump() if store else Layout().model_dump(),
            session=room.state() if room else dict(room=None, history=[], counts={}),
            playback=self.playback(),
            tracks=self.tracks(),
            screens=len(self.screens.players),
        )

    def scene_state(self):
        director = self.optional(Director)
        return director.snapshot() if director else {"run": None, "activities": {}, "lines": []}

    async def start_scene(self, body):
        options = body if isinstance(body, Options) else Options.model_validate(body)
        return await self.director.start(options)

    async def stop_scene(self, run=None):
        return await self.director.stop(run)

    async def control_scene(self, run, target, action):
        return await self.director.control(run, target, action)

    async def switch(self, room=None, expected=None):
        session = self.room
        active = await session.switch(room, expected=expected)
        if session is not self.optional(Session):
            raise ValueError("场次已失效")
        self._reset_scene()
        return active

    def _reset_scene(self):
        self.release()
        if perf := self.optional(Performance):
            perf.play(None)
        if screens := self.optional(Screens):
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
        active = self.room.active
        if not active or active["id"] != sid or active["platform"] not in ("simulated", "douyin"):
            raise ValueError("当前场次不接受注入")
        accepted = self.room.accept(sid, message)
        if accepted:
            director = self.optional(Director)
            if director:
                director.receive(message.kind, message.user, message.text, message.kind)
        return accepted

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
        return await self.broadcast.speak(text, mood)
