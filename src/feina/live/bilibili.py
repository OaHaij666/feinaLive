import asyncio
import json
import struct
import zlib
from contextlib import AsyncExitStack, suppress

import aiohttp

from . import Message


def normalize(packet):
    data = packet["data"]
    cmd = packet["type"].split(":")[0]
    if cmd == "DANMU_MSG":
        info = data["info"]
        return Message(
            subject_id=str(info[2][0] or ""),
            user=str(info[2][1])[:64] or "观众",
            text=info[1][:500],
            event_id=str(data.get("id_str") or ""),
        )
    d = data["data"]
    if cmd == "INTERACT_WORD_V2":
        d = d.get("pb_decoded", {})
        if not d:
            return None
        cmd = "INTERACT_WORD"
    user = d.get("uname") or "观众"
    if cmd == "LIKE_INFO_V3_CLICK":
        return Message(
            kind="like", user=user, text="点赞了直播间", event_id=str(d.get("id_str") or "")
        )
    if cmd == "SUPER_CHAT_MESSAGE":
        return Message(
            kind="chat",
            user=d.get("user_info", {}).get("uname") or user,
            subject_id=str(d.get("uid") or ""),
            text=d["message"][:500],
            event_id="sc-" + str(d["id"]) if d.get("id") else "",
        )
    if cmd == "GUARD_BUY":
        return Message(
            kind="gift",
            user=d.get("username") or user,
            text=f"{d.get('gift_name') or '大航海'} × {d.get('num', 1)}",
            event_id=str(d.get("order_id") or ""),
        )
    if cmd == "SEND_GIFT":
        return Message(
            kind="gift",
            user=user,
            text=f"{d['giftName']} × {d['num']}",
            event_id=str(d.get("tid") or ""),
        )
    if cmd == "INTERACT_WORD":
        return Message(
            kind="follow" if d.get("msg_type") == 2 else "join",
            user=user,
            text="关注了主播" if d.get("msg_type") == 2 else "进入直播间",
        )


HEADER = struct.Struct(">IHHII")
MAX_PACKET = 4 * 1024 * 1024
HANDSHAKE = 10
HEARTBEAT = 25
HEARTBEAT_TIMEOUT = 15


def packet(operation, data):
    return HEADER.pack(HEADER.size + len(data), HEADER.size, 1, operation, 1) + data


def packets(data, *, compressed=True):
    offset = 0
    while offset < len(data):
        length, header, version, operation, _ = HEADER.unpack_from(data, offset)
        end = offset + length
        if not HEADER.size <= header <= length or end > len(data):
            raise ValueError("invalid Bilibili packet length")
        payload = data[offset + header : end]
        if version == 2 and compressed:
            stream = zlib.decompressobj()
            expanded = stream.decompress(payload, MAX_PACKET + 1)
            if len(expanded) > MAX_PACKET or not stream.eof:
                raise ValueError("invalid Bilibili compressed packet")
            yield from packets(expanded, compressed=False)
        elif version in (0, 1):
            yield operation, payload
        offset = end


async def receive(socket):
    while True:
        message = await socket.receive()
        if message.type == aiohttp.WSMsgType.BINARY:
            for item in packets(message.data):
                yield item
        elif message.type in (
            aiohttp.WSMsgType.CLOSE,
            aiohttp.WSMsgType.CLOSED,
            aiohttp.WSMsgType.CLOSING,
            aiohttp.WSMsgType.ERROR,
        ):
            raise ConnectionError("B 站弹幕连接已断开")


def event(payload, emit):
    from bilibili_api.live import parse_interact_word_v2

    with suppress(KeyError, TypeError, ValueError, IndexError, AttributeError):
        data = json.loads(payload)
        command = data["cmd"]
        if command == "INTERACT_WORD_V2":
            from base64 import b64decode

            data["data"]["pb_decoded"] = parse_interact_word_v2(b64decode(data["data"]["pb"]))
        if event := normalize({"type": command, "data": data}):
            emit(event)


async def bilibili(room, emit, status):
    from bilibili_api.live import HEADERS, LiveRoom, get_buvid

    async with aiohttp.ClientSession() as client, AsyncExitStack() as stack:
        try:
            async with asyncio.timeout(HANDSHAKE):
                live = LiveRoom(int(room))
                real_room = await live.get_room_id()
                details = await live.get_danmu_info()
                buvid, _ = await get_buvid()
                verify = json.dumps(
                    dict(
                        uid=0,
                        roomid=real_room,
                        protover=2,
                        platform="web",
                        type=2,
                        buvid=buvid,
                        key=details["token"],
                    )
                ).encode()
                for host in details["host_list"]:
                    url = f"wss://{host['host']}:{host['wss_port']}/sub"
                    try:
                        async with asyncio.timeout(3):
                            ws = await stack.enter_async_context(
                                client.ws_connect(
                                    url,
                                    headers=HEADERS,
                                    max_msg_size=MAX_PACKET,
                                )
                            )
                    except (TimeoutError, aiohttp.ClientError):
                        continue
                    break
                else:
                    raise ConnectionError("无法连接 B 站弹幕服务器")
                await ws.send_bytes(packet(7, verify))
                async for operation, payload in (incoming := receive(ws)):
                    if operation == 8:
                        if json.loads(payload).get("code") != 0:
                            raise ConnectionError("B 站弹幕认证被拒绝")
                        break
        except TimeoutError:
            raise ConnectionError("B 站弹幕握手超时") from None
        status("已连接")
        clock = asyncio.get_running_loop().time
        next_heartbeat = clock()
        deadline = None
        pending = None
        try:
            while True:
                now = clock()
                if deadline is not None and now >= deadline:
                    raise ConnectionError("B 站弹幕心跳超时")
                if now >= next_heartbeat:
                    await ws.send_bytes(packet(2, b"[object Object]"))
                    deadline = now + HEARTBEAT_TIMEOUT
                    next_heartbeat = now + HEARTBEAT
                wait_until = (
                    min(next_heartbeat, deadline) if deadline is not None else next_heartbeat
                )
                # The read survives timer ticks so neither partial packets nor buffered notices are lost.
                if pending is None:
                    pending = asyncio.create_task(anext(incoming))
                done, _ = await asyncio.wait([pending], timeout=max(0, wait_until - clock()))
                if not done:
                    continue
                operation, payload = pending.result()
                pending = None
                if operation == 3:
                    deadline = None
                elif operation == 5:
                    event(payload, emit)
        finally:
            if pending is not None:
                pending.cancel()
                await asyncio.gather(pending, return_exceptions=True)
            await incoming.aclose()
