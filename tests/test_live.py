import asyncio
import json
import unittest
from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from aiohttp import WSMsgType

from feina.live import Message, Room, Session
from feina.live.platforms import Platform, Platforms
from tests.test_activities import until


class LivePlatforms(unittest.IsolatedAsyncioTestCase):
    async def test_extension_relay_discovery_timeout_and_disconnect(self):
        registry = Platforms()
        registry.register(
            Platform("extension", "示例", "relay", lambda _: None, idle="等待中继", lease=0.03)
        )
        session = Session(lambda *_: None, registry)
        self.addAsyncCleanup(session.close)
        self.assertEqual(session.describe()[0]["id"], "extension")
        room = await session.switch(Room(platform="extension", room="123"))
        sid = room["id"]
        self.assertEqual(room["status"], "等待中继")
        message = Message(user="测试", text="收到", event_id="1")
        self.assertTrue(session.inject(sid, message))
        self.assertFalse(session.inject(sid, message))
        self.assertEqual(session.active["status"], "已连接")
        await until(lambda: session.active["status"] == "中继已断开")
        session.relay(sid, True)
        self.assertEqual(session.active["status"], "已连接")
        session.relay(sid, False)
        self.assertEqual(session.active["status"], "中继已断开")
        await session.switch(expected=sid)
        with self.assertRaises(ValueError):
            session.relay(sid, True)

    async def test_connector_cleanup_failure_and_serialized_switch(self):
        entered = asyncio.Event()
        callbacks = []

        async def connector(room, emit, status):
            callbacks.extend((emit, status))
            entered.set()
            try:
                await asyncio.Future()
            finally:
                raise RuntimeError("fixture")

        registry = Platforms()
        registry.register(Platform("direct", "直连", "direct", lambda _: None, connector))
        registry.register(Platform("simulated", "模拟", "local", lambda _: None))
        session = Session(lambda *_: None, registry)
        self.addAsyncCleanup(session.close)
        old = await session.switch(Room(platform="direct"))
        await entered.wait()
        with self.assertRaisesRegex(ValueError, "连接清理失败"):
            await session.switch(Room())
        self.assertIsNone(session.state()["room"])
        self.assertFalse(callbacks[0](Message(user="旧观众", text="旧消息")))
        callbacks[1]("已连接")
        blocked = asyncio.Event()
        resume = asyncio.Event()

        async def prepare(_):
            blocked.set()
            await resume.wait()

        first = asyncio.create_task(session.switch(Room(room="first"), prepare=prepare))
        await blocked.wait()
        second = asyncio.create_task(session.switch(Room(room="second")))
        await asyncio.sleep(0)
        self.assertFalse(second.done())
        self.assertIsNone(session.active)
        resume.set()
        self.assertNotEqual((await first)["id"], (await second)["id"])
        self.assertEqual(session.active["room"], "second")
        self.assertFalse(session.accept(old["id"], Message(user="旧观众", text="旧消息")))


class BilibiliConnection(unittest.IsolatedAsyncioTestCase):
    async def exercise(self, mode):
        from feina.live import bilibili as adapter

        queue = asyncio.Queue()
        socket = SimpleNamespace(send_bytes=AsyncMock(), receive=queue.get)
        closed = asyncio.Event()

        @asynccontextmanager
        async def ws_connect(*_, **__):
            try:
                yield socket
            finally:
                closed.set()

        @asynccontextmanager
        async def client():
            yield SimpleNamespace(ws_connect=ws_connect)

        def binary(operation, body):
            queue.put_nowait(
                SimpleNamespace(
                    type=WSMsgType.BINARY, data=adapter.packet(operation, json.dumps(body).encode())
                )
            )

        if mode != "silent" and mode != "cancel":
            binary(8, {"code": -101 if mode == "reject" else 0})
        if mode == "remote":
            binary(5, {"cmd": "DANMU_MSG", "info": [0, "弹幕", [42, "观众"]]})
            queue.put_nowait(SimpleNamespace(type=WSMsgType.CLOSED))

        details = {"token": "fixture", "host_list": [{"host": "example.invalid", "wss_port": 443}]}
        states, events = [], []
        with (
            patch("bilibili_api.live.LiveRoom.get_room_id", new=AsyncMock(return_value=123)),
            patch("bilibili_api.live.LiveRoom.get_danmu_info", new=AsyncMock(return_value=details)),
            patch("bilibili_api.live.get_buvid", new=AsyncMock(return_value=("a", "b"))),
            patch.object(adapter.aiohttp, "ClientSession", client),
            patch.object(adapter, "HANDSHAKE", 0.05),
            patch.object(adapter, "HEARTBEAT_TIMEOUT", 0.03),
        ):
            connection = asyncio.create_task(adapter.bilibili("123", events.append, states.append))
            if mode == "cancel":
                await until(lambda: socket.send_bytes.await_count > 0)
                connection.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await connection
            else:
                with self.assertRaisesRegex(
                    ConnectionError,
                    {
                        "reject": "认证被拒绝",
                        "silent": "握手超时",
                        "remote": "已断开",
                        "heartbeat": "心跳超时",
                    }[mode],
                ):
                    await connection
        self.assertTrue(closed.is_set())
        self.assertEqual(states, ["已连接"] if mode in ("remote", "heartbeat") else [])
        self.assertEqual([item.text for item in events], ["弹幕"] if mode == "remote" else [])

    async def test_transport_lifecycle(self):
        for mode in ("reject", "silent", "remote", "cancel", "heartbeat"):
            with self.subTest(mode=mode):
                await self.exercise(mode)
