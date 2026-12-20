import asyncio
from typing import Literal

from fastapi import WebSocket, WebSocketDisconnect
from pydantic import Field

from feina.config import Record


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
                await ws.close(1013)
                return
            if frames:
                scale, packet = value
                if isinstance(packet, bytes):
                    await ws.send_bytes(bytes([round(scale * 100)]) + packet)
                else:
                    await ws.send_json({**packet, "scale": scale})
            else:
                await ws.send_json(value)

    workers = [asyncio.create_task(input_loop()), asyncio.create_task(output_loop())]
    try:
        done, _ = await asyncio.wait(workers, return_when=asyncio.FIRST_COMPLETED)
        for worker in done:
            worker.result()
    except (WebSocketDisconnect, OSError):
        pass
    except (TypeError, ValueError, KeyError, AttributeError):
        await ws.close(1008)
    finally:
        for worker in workers:
            worker.cancel()
        await asyncio.gather(*workers, return_exceptions=True)


def install(app, studio, role):
    @app.websocket("/stream")
    async def stream(ws: WebSocket):
        await ws.accept()
        if role == "portrait":
            with studio.stage.subscribe() as q:
                await duplex(ws, q, lambda _: None, frames=True)
            return
        screens = studio.screens
        with screens.attach(role == "control", studio.public, studio.release) as peer:
            if role == "control":
                peer.send("queue", studio.broadcast.state())

            def receive(packet):
                if peer is not screens.owner:
                    return
                kind = packet["type"]
                body = packet["body"]
                if kind == "progress":
                    studio.audio.report(**Progress.model_validate(body).model_dump())
                if kind == "tools":
                    if not isinstance(body, list) or len(body) > 128:
                        raise ValueError("工具声明过多")
                    studio.ui.register([Declaration.model_validate(t) for t in body])
                if kind == "result":
                    studio.ui.finish(body["id"], body.get("result"), body.get("error"))
                if kind == "mirror" and len(str(body)) < 1024:
                    screens.mirror(body)

            await duplex(ws, peer.queue, receive)
