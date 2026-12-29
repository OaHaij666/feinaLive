import asyncio
from typing import Literal

from fastapi import WebSocket, WebSocketDisconnect
from pydantic import Field

from feina.avatar.stage import Stage
from feina.config import Record
from feina.playout import Playback
from feina.studio.screens import Screens


class Progress(Record):
    id: str
    sequence: int = Field(ge=0)
    phase: Literal["playing", "paused", "loading", "ended", "failed"]
    position: float = Field(ge=0, le=7200)
    duration: float = Field(default=0, ge=0, le=7200)
    level: float = Field(ge=0, le=1)


class Declaration(Record):
    name: str = Field(pattern=r"^[a-z][a-z0-9_]{0,35}\.[a-z][a-z0-9_]{0,32}$")
    description: str = Field(max_length=160)
    parameters: dict


async def duplex(ws, queue, receive, frames=False):
    async def input_loop():
        while True:
            packet = await ws.receive_json()
            receive(packet)

    async def output_loop():
        while True:
            value = await queue.get()
            if value is None:
                return 1013
            if frames:
                scale, packet = value
                if isinstance(packet, bytes):
                    await ws.send_bytes(bytes([round(scale * 100)]) + packet)
                else:
                    await ws.send_json({**packet, "scale": scale})
            else:
                await ws.send_json(value)

    async def shutdown():
        await ws.app.state.closing.wait()
        return 1012

    workers = [asyncio.create_task(input_loop()), asyncio.create_task(output_loop())]
    if hasattr(ws.app.state, "closing"):
        workers.append(asyncio.create_task(shutdown()))
    code = None
    try:
        done, _ = await asyncio.wait(workers, return_when=asyncio.FIRST_COMPLETED)
        for worker in done:
            code = worker.result() or code
    except (WebSocketDisconnect, OSError):
        return
    except (TypeError, ValueError, KeyError, AttributeError):
        code = 1008
    finally:
        for worker in workers:
            worker.cancel()
        await asyncio.gather(*workers, return_exceptions=True)
    if code:
        await ws.close(code)


def install(app, studio, role):
    @app.websocket("/stream")
    async def stream(ws: WebSocket):
        await ws.accept()
        if role == "portrait":
            stage = studio.optional(Stage)
            if stage is None:
                return await ws.close(1013)
            with stage.subscribe() as q:
                await duplex(ws, q, lambda _: None, frames=True)
            return
        screens = studio.optional(Screens)
        if screens is None:
            return await ws.close(1013)

        def release():
            if screens is studio.optional(Screens):
                studio.release()

        with screens.attach(role == "control", studio.public, release) as peer:
            if role == "control":
                peer.send("queue", studio.queue())

            def receive(packet):
                if peer is not screens.owner:
                    return
                kind = packet["type"]
                body = packet["body"]
                if kind == "result" and screens.on_result:
                    return screens.on_result(body["id"], body.get("result"), body.get("error"))
                if screens is not studio.optional(Screens):
                    return
                if kind == "caption" and screens.on_caption:
                    if isinstance(body, dict) and isinstance(body.get("id"), str):
                        screens.on_caption(body["id"], body.get("epoch"))
                if kind == "progress" and (audio := studio.optional(Playback)):
                    audio.report(**Progress.model_validate(body).model_dump())
                if kind == "tools":
                    if not isinstance(body, list) or len(body) > 128:
                        raise ValueError("工具声明过多")
                    studio.register([Declaration.model_validate(t) for t in body])
                if kind == "mirror" and len(str(body)) < 1024:
                    screens.mirror(body)

            await duplex(ws, peer.queue, receive)
