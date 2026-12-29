from __future__ import annotations

import asyncio
import logging
from collections import deque
from collections.abc import Callable
from typing import Literal
from uuid import uuid4

from pydantic import Field

from feina.config import Record

from .protocols import ConnectorMap


class Room(Record):
    platform: Literal["simulated", "bilibili", "douyin"] = "simulated"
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
        connectors: ConnectorMap,
        *,
        platforms=("simulated", "bilibili", "douyin"),
    ):
        self.platforms = platforms
        self.send = send
        self.connectors = connectors
        self.task: asyncio.Task | None = None
        self._lock = asyncio.Lock()
        self.closed = False
        self.active = None
        self.history = deque(maxlen=60)
        self.seen = {}
        self.counts = {}
        self._observers = set()

    def subscribe(self, callback):
        self._observers.add(callback)
        return lambda: self._observers.discard(callback)

    def state(self):
        return dict(room=self.active, history=list(self.history), counts=self.counts.copy())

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

    async def switch(self, room=None, *, expected=None):
        async with self._lock:
            if room and room.platform not in self.platforms:
                raise ValueError("当前直播插件只接受模拟房间，可在插件管理中切换实现")
            if self.closed and room:
                raise RuntimeError("直播会话已关闭")
            if expected is not None and (not self.active or self.active["id"] != expected):
                raise ValueError("当前场次已更换")
            if (
                room
                and room.platform == "bilibili"
                and (not room.room.isdecimal() or int(room.room) <= 0)
            ):
                raise ValueError("请输入数字房间号")
            self.active = None
            if self.task:
                self.task.cancel()
                _, pending = await asyncio.wait([self.task], timeout=10)
                if pending:
                    raise RuntimeError("上一个直播连接仍在运行")
                if not self.task.cancelled():
                    self.task.result()
                self.task = None
            self.history.clear()
            self.seen.clear()
            self.counts.clear()
            if room:
                sid = uuid4().hex
                source = self.connectors.get(room.platform)
                self.active = dict(
                    **room.model_dump(),
                    id=sid,
                    status="连接中"
                    if source
                    else ("等待授权中继" if room.platform == "douyin" else "已连接"),
                )
                if source:
                    self.task = asyncio.create_task(self._listen(source, room.room, sid))
            self.send("session", self.state())
            return self.active

    async def close(self):
        self.closed = True
        await self.switch()

    async def _listen(self, source, room, sid):
        def state(value):
            if self.active and self.active["id"] == sid:
                self.active["status"] = value
                self.send("session", self.state())

        while self.active and self.active["id"] == sid:
            try:
                await source(room, lambda m: self.accept(sid, m), state)
            except Exception as exc:
                logging.getLogger(__name__).warning("connector_retry %s", type(exc).__name__)
            state("连接中断，5 秒后重试")
            await asyncio.sleep(5)
