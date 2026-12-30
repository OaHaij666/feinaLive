import asyncio
from typing import Literal

from fastapi import WebSocket, WebSocketDisconnect
from pydantic import Field

from feina.avatar.output import PortraitOutput
from feina.config import Record
from feina.playout import Playback
from feina.studio.screens import Screens
from feina.studio.video import GameVideo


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
        mounted = None
        while True:
            value = await queue.get()
            if value is None:
                return 1013
            if isinstance(value, bytes):
                await ws.send_bytes(value)
            elif frames:
                mount = (value.revision, value.module)
                if mounted != mount:
                    mounted = mount
                    await ws.send_json(dict(type="mount", module=value.module))
                if isinstance(value.data, bytes):
                    await ws.send_bytes(bytes([round(value.scale * 100)]) + value.data)
                elif value.data is not None:
                    await ws.send_json(dict(type="frame", scale=value.scale, data=value.data))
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
    if role in ("control", "overlay"):

        @app.websocket("/game/{source}")
        async def video(ws: WebSocket, source: str):
            provider = studio.optional(GameVideo)
            await ws.accept()
            try:
                subscription = provider.subscribe(source) if provider else None
            except KeyError:
                subscription = None
            if subscription is None:
                return await ws.close(1013)
            with subscription as viewer:
                await duplex(ws, viewer, lambda _: None)

    if role == "control":

        @app.websocket("/capture/{source}")
        async def capture(ws: WebSocket, source: str):
            provider = studio.optional(GameVideo)
            await ws.accept()
            try:
                publisher = provider.publish(source, browser=True) if provider else None
            except KeyError:
                publisher = None
            if publisher is None:
                return await ws.close(1013)

            async def receive(send):
                while True:
                    async with asyncio.timeout(5):
                        data = await ws.receive_bytes()
                    send(data)

            try:
                with publisher as (send, stopped):
                    tasks = [
                        asyncio.create_task(receive(send)),
                        asyncio.create_task(stopped.wait()),
                        asyncio.create_task(ws.app.state.closing.wait()),
                    ]
                    try:
                        done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                        if not stopped.is_set():
                            for task in done:
                                task.result()
                        await ws.close(1012)
                    finally:
                        for task in tasks:
                            task.cancel()
                        await asyncio.gather(*tasks, return_exceptions=True)
            except WebSocketDisconnect:
                pass
            except (TimeoutError, ValueError, KeyError):
                await ws.close(1008)

    @app.websocket("/stream")
    async def stream(ws: WebSocket):
        await ws.accept()
        if role == "portrait":
            output = studio.optional(PortraitOutput)
            if output is None:
                return await ws.close(1013)
            with output.subscribe() as q:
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
                if kind == "result":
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
