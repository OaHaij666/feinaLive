import asyncio
from contextlib import contextmanager
from dataclasses import dataclass, field


@dataclass(eq=False)
class Peer:
    queue: asyncio.Queue = field(default_factory=lambda: asyncio.Queue(192))

    def send(self, event, body):
        if self.queue.full():
            while not self.queue.empty():
                self.queue.get_nowait()
            self.queue.put_nowait(None)
        else:
            self.queue.put_nowait({"type": event, "body": body})


class Screens:
    def __init__(self):
        self.players = []
        self.desks = set()
        self.values = {}
        self.closed = False
        self.declarations = ()
        self._tool_binding = None
        self.on_caption = None
        self.epoch = 0

    def bind_tools(self, result, detach):
        if self._tool_binding is not None:
            raise RuntimeError("直播页已有组件工具绑定")
        binding = (result, detach)
        self._tool_binding = binding

        def remove():
            if self._tool_binding is binding:
                self._tool_binding = None

        return remove

    def on_result(self, token, result, error):
        if self._tool_binding:
            self._tool_binding[0](token, result, error)

    def close(self):
        self.closed = True
        for peer in (*self.desks, *self.players):
            while not peer.queue.empty():
                peer.queue.get_nowait()
            peer.queue.put_nowait(None)

    def mirror(self, body):
        kind = body.get("kind")
        value = body.get("value")
        if (
            isinstance(kind, str)
            and len(kind) <= 36
            and isinstance(value, str)
            and len(value) <= 256
        ):
            self.values[kind] = value
            self.cast("mirror", dict(kind=kind, value=value))

    def prune(self, active):
        self.values = {k: v for k, v in self.values.items() if k in active}

    @property
    def owner(self):
        return self.players[0] if self.players else None

    def require(self):
        if not self.owner:
            raise ValueError("请先在 OBS 中加载直播页，或打开直播页测试")
        return self.owner

    def direct(self, event, body):
        if self.owner:
            self.owner.send(event, body)

    def control(self, event, body):
        for desk in self.desks:
            desk.send(event, body)

    def cast(self, event, body):
        for peer in (*self.desks, *self.players):
            peer.send(event, body)

    @contextmanager
    def attach(self, desk, init, on_release):
        peer = Peer()
        if desk:
            self.desks.add(peer)
        else:
            if not self.players:
                self.epoch += 1
            self.players.append(peer)
        try:
            peer.send("init", init(peer is self.owner))
            self.cast("screens", len(self.players))
            yield peer
        finally:
            if desk:
                self.desks.remove(peer)
            else:
                primary = peer is self.owner
                self.players.remove(peer)
                if primary:
                    self.epoch += 1
                    self.values.clear()
                    self.declarations = ()
                    if self._tool_binding:
                        self._tool_binding[1]()
                    on_release()
                    if self.owner and not self.closed:
                        self.owner.send("init", init(True))
                self.cast("screens", len(self.players))
