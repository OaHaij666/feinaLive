from __future__ import annotations

import asyncio
import logging
from collections import deque
from collections.abc import Callable
from typing import Literal
from uuid import uuid4

from pydantic import Field

from feina.config import Record

from .platforms import Platforms
from .protocols import ConnectorMap


class Room(Record):
    platform: str = Field(default="simulated", min_length=1, max_length=80)
    room: str = Field(default="排练室 01", min_length=1, max_length=80)


class Message(Record):
    kind: Literal["chat", "gift", "follow", "join", "like"] = "chat"
    user: str = Field(min_length=1, max_length=64)
    text: str = Field(min_length=1, max_length=500)
    event_id: str = Field(default="", max_length=128)
    subject_id: str = Field(default="", max_length=128, exclude=True, repr=False)


class Session:
    def __init__(
        self,
        send: Callable[[str, dict], None],
        registry: Platforms | ConnectorMap,
        *,
        only: str | None = None,
        stop_timeout: float = 10,
    ):
        if not isinstance(registry, Platforms):
            # Keep local embedders that supply a connector mapping working.
            from dataclasses import replace

            from .builtin import BILIBILI, DOUYIN, SIMULATED

            connectors, registry = registry, Platforms()
            for item in (SIMULATED, BILIBILI, DOUYIN):
                source = connectors.get(item.id)
                if item.id == SIMULATED.id or item.mode == "relay" or source:
                    registry.register(replace(item, connector=source))
        self.registry = registry
        self.only = only
        self.send = send
        self.task: asyncio.Task | None = None
        self._source_platform: str | None = None
        self._stop_timeout = stop_timeout
        self._lock = asyncio.Lock()
        self.closed = False
        self.active = None
        self.history = deque(maxlen=60)
        self.seen = {}
        self.counts = {}
        self._observers = set()
        self._renew = asyncio.Event()
        self._deadline = 0.0
        self._prepare = None
        self._dirty = False

    @property
    def platforms(self):
        return tuple(key for key in self.registry.items if self.only is None or key == self.only)

    def describe(self):
        return [self.registry.items[key].describe() for key in self.platforms]

    def connection(self):
        if not self.task:
            return None
        phase = "active" if self.active else ("stopped" if self.task.done() else "retiring")
        return {"platform": self._source_platform, "phase": phase}

    def subscribe(self, callback):
        self._observers.add(callback)
        return lambda: self._observers.discard(callback)

    def state(self):
        return dict(
            room=self.active.copy() if self.active else None,
            history=list(self.history),
            counts=self.counts.copy(),
        )

    def accept(self, session, event):
        if not self.active or self.active["id"] != session:
            return False
        eid = event.event_id or uuid4().hex
        if eid in self.seen:
            return False
        self.seen[eid] = True
        if len(self.seen) > 4096:
            self.seen.pop(next(iter(self.seen)))
        item = dict(**event.model_dump(exclude={"event_id"}), id=eid, session=session)
        self.history.append(item)
        self.counts[event.kind] = self.counts.get(event.kind, 0) + 1
        self.send("event", dict(item=item, counts=self.counts.copy()))
        for observer in tuple(self._observers):
            try:
                observer(
                    dict(item, subject_id=event.subject_id) if event.subject_id else item.copy()
                )
            except Exception as exc:
                logging.getLogger(__name__).warning("live_observer_failed %s", type(exc).__name__)
        return True

    def _current(self, sid):
        return self.active is not None and self.active["id"] == sid

    def _status(self, sid, value):
        if self._current(sid) and self.active["status"] != value:
            self.active["status"] = value
            self.send("session", self.state())

    def _input(self, sid):
        platform = self.registry.items.get(self.active["platform"]) if self._current(sid) else None
        if not platform or platform.mode == "direct":
            raise ValueError("当前场次不接受注入")
        return platform

    def inject(self, sid, message):
        platform = self._input(sid)
        if platform.mode == "relay":
            self._heartbeat(sid, platform)
        return self.accept(sid, message)

    def relay(self, sid, connected):
        platform = self._input(sid)
        if platform.mode != "relay":
            raise ValueError("当前场次未使用中继")
        if connected:
            self._heartbeat(sid, platform)
        else:
            self._deadline = 0.0
            self._renew.set()
            self._status(sid, platform.offline)

    def _heartbeat(self, sid, platform):
        self._deadline = asyncio.get_running_loop().time() + platform.lease
        self._renew.set()
        self._status(sid, platform.online)

    async def _watch_relay(self, sid, platform):
        clock = asyncio.get_running_loop().time
        while self._current(sid):
            self._renew.clear()
            try:
                delay = max(0, self._deadline - clock()) if self._deadline else None
                async with asyncio.timeout(delay):
                    await self._renew.wait()
            except TimeoutError:
                if self._deadline and self._deadline <= clock():
                    self._deadline = 0.0
                    self._status(sid, platform.offline)

    async def switch(self, room=None, *, expected=None, prepare=None, only_platform=None):
        async with self._lock:
            if only_platform and only_platform not in (
                self._source_platform,
                self.active["platform"] if self.active else None,
            ):
                return
            if self.closed and room:
                raise RuntimeError("直播会话已关闭")
            if expected is not None and not self._current(expected):
                raise ValueError("当前场次已更换")
            if room:
                if room.platform not in self.platforms:
                    raise ValueError("当前直播插件未启用该平台")
                platform = self.registry.items[room.platform]
                platform.validate(room.room)
            if prepare is not None:
                self._prepare = prepare
            previous = self.active
            self._dirty = self._dirty or previous is not None
            self.active = None
            self.history.clear()
            self.seen.clear()
            self.counts.clear()
            self._deadline = 0.0
            if previous:
                self.send("session", self.state())
            try:
                await self._stop_source()
            finally:
                if self._prepare:
                    await self._prepare(self._dirty)
                    self._dirty = False
            if room:
                if self.closed or self.registry.items.get(platform.id) is not platform:
                    raise ValueError("直播平台已停用")
                sid = uuid4().hex
                self.active = dict(
                    **room.model_dump(),
                    id=sid,
                    status=platform.idle,
                    label=platform.label,
                    mode=platform.mode,
                )
                if platform.connector:
                    self.task = asyncio.create_task(self._listen(platform, room.room, sid))
                elif platform.mode == "relay":
                    self.task = asyncio.create_task(self._watch_relay(sid, platform))
                if self.task:
                    self._source_platform = platform.id
                self.send("session", self.state())
            return self.active.copy() if self.active else None

    async def _stop_source(self):
        if not self.task:
            return
        if not self.task.done() and not self.task.cancelling():
            self.task.cancel()
        _, pending = await asyncio.wait([self.task], timeout=self._stop_timeout)
        if pending:
            raise ValueError("上一个直播连接仍在退出，请稍后重试")
        task, self.task = self.task, None
        self._source_platform = None
        if not task.cancelled() and task.exception():
            logging.getLogger(__name__).warning(
                "live_connection_cleanup_failed %s", type(task.exception()).__name__
            )
            raise ValueError("上一个直播连接清理失败，已断开，请重试")

    async def deactivate(self, platform):
        await self.switch(only_platform=platform)

    async def close(self):
        self.closed = True
        await self.switch()

    async def _listen(self, platform, room, sid):
        delay = 2
        while self._current(sid):
            valid = [True]

            def state(value, valid=valid):
                nonlocal delay
                if valid[0] and self._current(sid):
                    if value == platform.online:
                        delay = 2
                    self._status(sid, value)

            def emit(message, valid=valid):
                return valid[0] and self.accept(sid, message)

            state(platform.idle)
            reason = "连接已断开"
            try:
                await platform.connector(room, emit, state)
            except Exception as exc:
                if not self._current(sid):
                    raise
                if type(exc) is ConnectionError and exc.args:
                    reason = str(exc)[:100]
                else:
                    reason = "连接异常"
                    logging.getLogger(__name__).warning("connector_retry %s", type(exc).__name__)
            finally:
                valid[0] = False
            if self._current(sid):
                self._status(sid, f"{reason}，{delay} 秒后重试")
                await asyncio.sleep(delay)
                delay = min(30, delay * 2)
