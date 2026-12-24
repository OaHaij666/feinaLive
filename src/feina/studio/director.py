"""Composition for the first FeinaLive scene. It is intentionally small and inspectable."""

import asyncio
from collections import deque
from dataclasses import asdict, dataclass
from types import SimpleNamespace
from uuid import uuid4

from feina.activity.agent import AgentProgram
from feina.contracts.activity import Activity, Mode, Notice
from feina.studio.roles import GAME, HOST, Game, Host, Options, Rehearsal


@dataclass
class Run:
    id: str
    options: Options
    host: str
    game: str | None
    unregister: list
    lines: deque
    error: str | None = None


class ScriptProgram:
    def __init__(self, show, role):
        self.show = show
        self.role = role
        self.actor = Rehearsal(role)

    async def step(self, mail):
        prompt = SimpleNamespace(
            input=self.show.role_task(self.role), notes=[f"[{n.source}] {n.text}" for n in mail]
        )
        raw = (await self.actor.decide(prompt)).text
        result = await (
            Host(self.show).decide(raw) if self.role == "host" else Game(self.show).decide(raw)
        )
        return result

    async def close(self):
        pass


class DirectorService:
    def __init__(
        self,
        ctx,
        activities,
        actions,
        perception,
        memory,
        registry,
        store,
    ):
        self.ctx = ctx
        self.activities = activities
        self.harness = None
        self.builder = None
        self.model = None
        self.actions = actions
        self.perception = perception
        self.memory = memory
        self.registry = registry
        self.broadcast = None
        self.store = store
        self.run: Run | None = None
        self._lock = asyncio.Lock()

    def bind_agent(self, harness, builder, model):
        self.harness = harness
        self.builder = builder
        self.model = model

    async def unbind_agent(self):
        async with self._lock:
            if self.run:
                await self._stop_locked(self.run)
            self.harness = self.builder = self.model = None

    def bind_broadcast(self, broadcast):
        self.broadcast = broadcast

    def unbind_broadcast(self):
        self.broadcast = None

    def snapshot(self):
        run = self.run
        return {
            "run": run.id if run else None,
            "options": run.options.model_dump() if run else None,
            "activities": (
                {
                    "host": asdict(self.activities.view(run.host)),
                    **({"game": asdict(self.activities.view(run.game))} if run.game else {}),
                }
                if run
                else {}
            ),
            "lines": list(run.lines) if run else [],
            "error": run.error if run else None,
        }

    @property
    def options(self):
        return self.run.options if self.run else Options()

    def role_task(self, role):
        return (
            self.run.options.goal if role == "game" and self.run else "保持自然，观察是否需要回应。"
        )

    def context(self, role):
        profile = self.store["profile"]
        note = self.memory.recall(profile.name)
        return lambda: (profile.prompt + "\n角色笔记：" + note + "\n") if role == "host" else ""

    def _model_program(self, role):
        if not self.harness or not self.builder or not self.model:
            raise RuntimeError("模型活动需要启用语言模型和 Agent 插件")
        run = self.run
        names = run.options.host_tools if role == "host" else run.options.game_tools
        task = "主持直播并保持自然。" if role == "host" else "推进当前游戏活动。"
        return AgentProgram(
            self.harness,
            self.builder,
            self.model,
            self.actions,
            resources={name: ("game" if role == "game" else "host") for name in names},
            system=HOST if role == "host" else GAME,
            context=self.context(role),
            task=task,
            decide=Host(self).decide if role == "host" else Game(self).decide,
        )

    def _program(self, role):
        return (
            ScriptProgram(self, role)
            if self.run.options.mode == "rehearsal"
            else self._model_program(role)
        )

    async def start(self, options: Options):
        async with self._lock:
            if self.ctx.retiring:
                raise RuntimeError("导演服务正在关闭")
            if self.run:
                raise ValueError("当前已有活动场景")
            run = Run(uuid4().hex, options, "", None, [], deque(maxlen=80))
            self.run = run
            try:
                run.host = f"{run.id}-host"
                run.unregister.append(
                    self.activities.register(Activity(run.host, lambda: self._program("host")))
                )
                if options.game:
                    run.game = f"{run.id}-game"
                    run.unregister.append(
                        self.activities.register(Activity(run.game, lambda: self._program("game")))
                    )
                await self.activities.start(run.host)
                if run.game:
                    await self.activities.start(run.game)
                return self.snapshot()
            except BaseException:
                await self._stop_locked(run)
                raise

    async def _stop_locked(self, run):
        for name in [run.host, run.game]:
            if name:
                try:
                    await self.activities.stop(name)
                except Exception:
                    pass
        for remove in reversed(run.unregister):
            try:
                await remove()
            except Exception:
                pass
        if self.run is run:
            self.run = None

    async def stop(self, run=None):
        async with self._lock:
            if self.run and (run is None or run == self.run.id):
                await self._stop_locked(self.run)
            elif run:
                self._require(run)

    def _require(self, run):
        if not self.run or self.run.id != run:
            raise ValueError("场景已结束或已经切换")
        return self.run

    async def control(self, run, target, action):
        async with self._lock:
            current = self._require(run)
            name = current.host if target == "host" else current.game if target == "game" else None
            if not name:
                raise ValueError("未知活动")
            if action == "pause":
                await self.activities.pause(name)
            elif action == "resume":
                await self.activities.resume(name)
            elif action == "stop":
                await self.activities.stop(name)
            elif action == "start":
                await self.activities.start(name)
            else:
                raise ValueError("未知活动操作")
            return self.snapshot()

    def receive(self, source, user, message, kind):
        if not self.run:
            return False
        mode = Mode.PROACTIVE if kind in ("gift", "follow", "join") else Mode.PASSIVE
        priority = 0.9 if kind == "gift" else 0.6
        return self.activities.send(
            self.run.host, Notice(f"{user}：{message}", mode, kind, user, 60, priority)
        )

    def record(self, source, message):
        if not self.run:
            return
        self.run.lines.append({"source": source, "text": message})

    async def say(self, message, mood):
        self.record("host", message)
        if not self.run.options.speak or not self.broadcast:
            return
        try:
            await self.broadcast.speak(message, mood)
        except (ValueError, RuntimeError):
            pass

    async def adjust_game(self, action):
        if self.run and self.run.game:
            await self.control(self.run.id, "game", action)

    def signal_id(self, delivery):
        return uuid4().hex

    async def close(self):
        async with self._lock:
            if self.run:
                await self._stop_locked(self.run)
