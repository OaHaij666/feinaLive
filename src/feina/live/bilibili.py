import asyncio
from contextlib import suppress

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


async def bilibili(room, emit, status):
    from bilibili_api.live import LiveDanmaku

    client = LiveDanmaku(int(room), max_retry=2)

    async def receive(packet):
        with suppress(KeyError, TypeError, ValueError, IndexError, AttributeError):
            if event := normalize(packet):
                emit(event)

    async def ready(_):
        status("已连接")

    client.on("VERIFICATION_SUCCESSFUL")(ready)
    for name in (
        "DANMU_MSG",
        "SEND_GIFT",
        "INTERACT_WORD",
        "INTERACT_WORD_V2",
        "LIKE_INFO_V3_CLICK",
        "SUPER_CHAT_MESSAGE",
        "GUARD_BUY",
    ):
        client.on(name)(receive)
    try:
        await client.connect()
    finally:
        with suppress(Exception), asyncio.timeout(4):
            await client.disconnect()
