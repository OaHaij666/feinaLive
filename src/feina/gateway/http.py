from contextlib import ExitStack
from dataclasses import asdict
from typing import Annotated, Literal

from fastapi import HTTPException, Response, UploadFile
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from pydantic import Field

from feina.avatar import Cue, Mood
from feina.config import Record
from feina.live import Message, Room
from feina.playout import Buffer
from feina.studio.roles import Options
from feina.studio.screens import Screens
from feina.voice import media_type
from feina.voice.audio import describe

from . import generation


class ConditionalUpdate(Record):
    expected: dict
    value: dict


class Speech(Record):
    text: str = Field(min_length=1, max_length=800)
    mood: Mood = "neutral"


class EmbeddingInput(Record):
    texts: list[Annotated[str, Field(min_length=1, max_length=16000)]] = Field(
        min_length=1, max_length=64
    )


class Command(Record):
    action: Literal["pause", "resume", "stop", "volume"]
    volume: float = Field(default=0.85, ge=0, le=1)


class Invocation(Record):
    arguments: dict = Field(default_factory=dict)


class SceneRun(Record):
    run: str = Field(min_length=1, max_length=64)


class SceneMessage(SceneRun):
    target: str = Field(min_length=1, max_length=100)
    text: str = Field(min_length=1, max_length=500)


class NoteEdit(Record):
    character: str = Field(min_length=1, max_length=32)
    expected: str = Field(max_length=2000)
    notes: str = Field(max_length=2000)


class Confirmation(Record):
    resource: str = Field(min_length=1, max_length=128)


class TeamCommand(SceneRun):
    op: Literal[
        "delegate",
        "answer",
        "cancel",
        "update",
        "delete",
        "forget",
        "edit",
        "propose",
        "fulfilled",
        "explain",
        "cancelled",
    ]
    id: str = Field(default="", max_length=100)
    key: str = Field(default="", max_length=128)
    kind: str = Field(default="research", max_length=80)
    target: Literal["mind", "social", "focus"] = "social"
    revision: int = Field(default=0, ge=0)
    text: str = Field(default="", max_length=500)
    question_id: str = Field(default="", max_length=64)


class SceneControl(SceneRun):
    target: str = Field(min_length=1, max_length=100)
    action: Literal["pause", "resume", "stop", "start"]


class TrackResponse(Response):
    def __init__(self, library, key):
        super().__init__()
        self.library = library
        self.key = key

    async def __call__(self, scope, receive, send):
        with ExitStack() as assets:
            try:
                path, mime = assets.enter_context(self.library.asset(self.key))
            except KeyError:
                await Response(status_code=404)(scope, receive, send)
                return
            await FileResponse(path, media_type=mime)(scope, receive, send)


def outputs(app, s):
    @app.get("/audio/{token}")
    async def audio(token: str):
        clip = s.audio.clip
        if not clip or clip.id != token:
            raise HTTPException(404)
        if isinstance(clip.audio, Buffer):
            return StreamingResponse(clip.audio.read(), media_type=clip.mime)
        return Response(clip.audio, media_type=clip.mime)

    @app.get("/tracks/{key}")
    async def track(key: str):
        return TrackResponse(s.library, key)


def controls(app, s):
    generation.install(app, s)

    @app.get("/api/state")
    async def state():
        return s.state()

    @app.post("/api/embeddings")
    async def embeddings(body: EmbeddingInput):
        return asdict(await s.embedding.embed(tuple(body.texts)))

    @app.get("/api/settings")
    async def settings():
        return await s.settings.describe()

    @app.put("/api/settings/{key}")
    async def update(key: str, body: dict):
        return await s.settings.update(key, body)

    @app.patch("/api/settings/{key}")
    async def compare_and_update(
        key: Literal["layout", "scenes", "tools"], body: ConditionalUpdate
    ):
        saved = await s.settings.compare_and_update(key, body.expected, body.value)
        if saved is None:
            return JSONResponse(
                {"error": "配置已在其他窗口更新", "current": s.settings.store[key].model_dump()},
                409,
            )
        return saved

    @app.get("/api/activities")
    async def activities():
        return s.director.snapshot()

    @app.post("/api/activities/start")
    async def start_activity(body: Options):
        return await s.director.start(body.model_dump())

    @app.post("/api/activities/stop")
    async def stop_activity(body: SceneRun):
        return await s.director.stop(body.run)

    @app.post("/api/activities/message")
    async def message(body: SceneMessage):
        return s.director.message(body.run, body.target, body.text)

    @app.get("/api/activities/records")
    async def activity_records(run: str, offset: int = 0):
        return s.director.records(run, offset)

    @app.post("/api/activities/team")
    async def team_command(body: TeamCommand):
        return s.director.operate(**body.model_dump())

    @app.post("/api/activities/confirm")
    async def confirm(body: Confirmation):
        return s.director.confirm(body.resource)

    @app.get("/api/activities/memory")
    async def notes():
        character = s.settings.store["profile"].name
        return {"character": character, "notes": s.memory.recall(character)}

    @app.post("/api/activities/memory")
    async def edit_notes(body: NoteEdit):
        if s.settings.store["profile"].name != body.character:
            raise ValueError("当前角色已切换，请重新读取笔记")
        s.memory.save(body.character, body.expected, body.notes)
        return await notes()

    @app.post("/api/activities/control")
    async def control_activity(body: SceneControl):
        return await s.director.control(body.run, body.target, body.action)

    @app.post("/api/room")
    async def connect(body: Room):
        return await s.switch(body)

    @app.delete("/api/room/{sid}")
    async def disconnect(sid: str):
        await s.switch(expected=sid)
        return {"stopped": True}

    @app.post("/api/room/{sid}/events")
    async def publish(sid: str, body: Message):
        return {"accepted": s.inject(sid, body)}

    @app.post("/api/room/{sid}/heartbeat")
    async def heartbeat(sid: str):
        s.relay(sid, True)
        return {"connected": True}

    @app.delete("/api/room/{sid}/heartbeat")
    async def close_relay(sid: str):
        s.relay(sid, False)
        return {"connected": False}

    @app.post("/api/preview")
    async def preview(body: Speech):
        data, mime = await s.speech.synthesize(body.text)
        info = describe(data)
        headers = {"X-Audio-Bytes": str(info.size)}
        if info.duration is not None:
            headers.update(
                {
                    "X-Audio-Duration": str(info.duration),
                    "X-Audio-Rate": str(info.sample_rate),
                    "X-Audio-Channels": str(info.channels),
                }
            )
        return Response(data, media_type=mime, headers=headers)

    @app.post("/api/say")
    async def say(body: Speech):
        return {"id": await s.speak(body.text, body.mood)}

    @app.post("/api/queue", status_code=202)
    async def enqueue(body: Speech):
        s.speech.validate_text(body.text)
        return {"id": s.broadcast.enqueue(body.text, body.mood)}

    @app.delete("/api/queue/{identifier}")
    async def remove_line(identifier: str):
        s.broadcast.remove(identifier)
        return s.broadcast.state()

    @app.post("/api/control")
    async def control(body: Command):
        s.command(body.action, body.volume)
        return s.audio.state()

    @app.post("/api/perform")
    async def perform(body: Cue):
        s.perf.play(body)
        return body

    @app.post("/api/invoke/{name}")
    async def invoke(name: str, body: Invocation):
        return {"result": await s.calls.invoke(name, body.arguments, manual=True)}

    @app.post("/api/tracks")
    async def upload(file: UploadFile):
        content = await file.read(32 * 1024 * 1024 + 1)
        if len(content) > 32 * 1024 * 1024:
            raise ValueError("素材超过 32 MB")
        s.library.add(file.filename or "素材", content, media_type(content))
        if screens := s.optional(Screens):
            screens.cast("tracks", s.library.list())
        return s.library.list()

    @app.delete("/api/tracks/{key}")
    async def remove(key: str):
        s.library.delete(key)
        if screens := s.optional(Screens):
            screens.cast("tracks", s.library.list())
        return s.library.list()
