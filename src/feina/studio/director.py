"""Own a single explicit show. No kernel mutation from activity callbacks."""

import asyncio
from collections import deque
from dataclasses import asdict, dataclass, field
from types import SimpleNamespace
from uuid import uuid4

from feina.activity.agent import AgentProgram
from feina.contracts.activity import Activity, Mode, Next, Notice, State
from feina.contracts.cognition import Command

from .roles import Options, Rehearsal


@dataclass
class Run:
    options: Options
    character: str
    id: str = field(default_factory=lambda: uuid4().hex)
    removers: dict = field(default_factory=dict)
    lines: deque = field(default_factory=lambda: deque(maxlen=80))
    spoken: set = field(default_factory=set)
    used: dict = field(default_factory=lambda: {"host": 0, "game": 0})
    error: str | None = None
    manual_hold: bool = False
    closing: bool = False

    def key(self, role):
        return f"{self.id}-{role}"


class ScriptProgram:
    def __init__(self, role, policy):
        self.policy = policy
        self.actor = Rehearsal(role)

    async def step(self, mail):
        prompt = SimpleNamespace(
            input=self.policy.task, notes=[f"[{n.source}] {n.text}" for n in mail]
        )
        return await self.policy.decide((await self.actor.decide(prompt)).text)

    async def close(self):
        pass


class Budgeted:
    """Count admitted turns, including interrupted and failed attempts, across restarts."""

    def __init__(self, run, role, program):
        self.run = run
        self.role = role
        self.program = program

    def steer(self, notice):
        receive = getattr(self.program, "steer", None)
        return bool(receive and receive(notice))

    async def step(self, mail):
        if self.run.closing or self.run.used[self.role] >= self.run.options.turns:
            return Next.finish()
        self.run.used[self.role] += 1
        plan = await self.program.step(mail)
        return Next.finish() if self.run.used[self.role] >= self.run.options.turns else plan

    async def close(self):
        await self.program.close()


class DirectorService:
    def __init__(self, retiring, activities, actions, perception, registry, store, screens):
        self.retiring = retiring
        self.activities = activities
        self.actions = actions
        self.perception = perception
        self.memory = None
        self.registry = registry
        self.store = store
        self.screens = screens
        self.agent = None
        self.broadcast = None
        self.roles = {}
        self.run: Run | None = None
        self.lock = asyncio.Lock()

    def register(self, role, factory):
        if role in self.roles:
            raise ValueError("活动角色重复")
        self.roles[role] = factory

        async def unregister():
            async with self.lock:
                if self.run and role in self.run.removers:
                    if role == "host":
                        await self._stop(self.run)
                    else:
                        await self._remove(self.run, role)
                del self.roles[role]

        return unregister

    async def unbind_agent(self):
        async with self.lock:
            self.agent = None
            if self.run and self.run.options.mode == "model":
                await self._stop(self.run)

    def unbind_broadcast(self):
        if self.run and self.run.options.speak:
            self._retract(self.run)
        self.broadcast = None

    @property
    def options(self):
        return self.run.options

    def available(self):
        return {tool["name"] for tool in self.registry.describe()}

    def snapshot(self):
        run = self.run
        return dict(
            run=run.id if run else None,
            options=run.options.model_dump() if run else None,
            activities={
                role: dict(**asdict(self.activities.view(run.key(role))), used=run.used[role])
                for role in run.removers
            }
            if run and not run.closing
            else {},
            lines=list(run.lines) if run else [],
            error=run.error if run else None,
            roles=list(self.roles),
            memory=self.memory is not None,
            model=bool(self.agent and self.store["text"].provider != "disabled"),
            speech=bool(self.broadcast and self.screens.owner),
            blocked=list(self.actions.blocked()),
            tools=sorted(self.available()),
            character=self.store["profile"].name,
        )

    def _context(self, run, role):
        profile = self.store["profile"]
        if profile.name != run.character:
            raise ValueError("活动角色已变更，请重新启动")
        if role == "game":
            return f"你正在为 {run.character} 操作游戏。\n"
        note = self.memory.recall(run.character) if self.memory else ""
        status = self.activities.view(run.key("game")).state if "game" in run.removers else "未启用"
        return f"主播名：{run.character}\n{profile.prompt}\n角色笔记：{note}\n游戏状态：{status}\n"

    def _program(self, role):
        run = self.run
        policy = self.roles[role](self)
        if run.options.mode == "rehearsal":
            program = ScriptProgram(role, policy)
        else:
            if not self.agent:
                raise ValueError("请先启用场景模型桥")
            names = run.options.host_tools if role == "host" else run.options.game_tools

            def resource(name):
                if name.startswith("avatar."):
                    return "avatar"
                if name in run.options.game_tools:
                    return "game"
                return "host"

            route = self.store["text"]

            def guard():
                if self.retiring() or run.closing or run is not self.run:
                    raise asyncio.CancelledError
                if self.store["text"] != route or self.store["profile"].name != run.character:
                    raise ValueError("模型或角色已切换，请重新启动活动")

            program = AgentProgram(
                *self.agent,
                self.actions,
                resources={n: resource(n) for n in names},
                system=policy.system,
                guard=guard,
                model_id=run.options.host_model if role == "host" else run.options.game_model,
                context=lambda: self._context(run, role),
                task=policy.task,
                decide=policy.decide,
            )
        return Budgeted(run, role, program)

    def _validate(self, options):
        if self.retiring():
            raise RuntimeError("场景正在关闭")
        if self.run:
            raise ValueError("已有活动，请先停止当前场景")
        if "host" not in self.roles or (options.game and "game" not in self.roles):
            raise ValueError("请在插件管理中启用对应的活动")
        if options.speak and not (self.broadcast and self.screens.owner):
            raise ValueError("请启用播报队列并打开直播页后再送播")
        names = set(options.host_tools + options.game_tools)
        if options.mode == "rehearsal":
            if names:
                raise ValueError("离线排练无需工具授权")
            return
        if not self.agent or self.store["text"].provider == "disabled":
            raise ValueError("请在服务与角色中配置语言模型，并启用场景模型桥")
        if options.game and not options.game_tools:
            raise ValueError("请至少为游戏活动选择一个工具")
        if not options.game and options.game_tools:
            raise ValueError("游戏活动未启用")
        if names - self.available():
            raise ValueError("部分工具已离线或不允许自动调用，请重新选择")
        if self.actions.blocked():
            raise ValueError("请先核对结果未知的操作")

    async def start(self, options):
        options = Options.model_validate(options)
        async with self.lock:
            self._validate(options)
            run = self.run = Run(options, self.store["profile"].name)
            try:
                for role in ("host", "game") if options.game else ("host",):
                    spec = Activity(run.key(role), lambda role=role: self._program(role))
                    run.removers[role] = self.activities.register(spec)
                for role in run.removers:
                    await self.activities.start(run.key(role))
                return self.snapshot()
            except BaseException:
                await self._stop(run)
                raise

    async def _remove(self, run, role):
        remove = run.removers.pop(role)
        try:
            await remove()
        except BaseException:
            run.removers[role] = remove
            raise

    def _retract(self, run):
        if self.broadcast and run.spoken:
            self.broadcast.retract(run.spoken)
        run.spoken.clear()
        self.screens.cast("line", {"text": ""})

    async def _stop(self, run):
        run.closing = True
        self._retract(run)
        # Let teardown finish even if the browser disconnects while a tool is settling.
        task = asyncio.create_task(self._drain(run))
        cancelled = False
        while not task.done():
            try:
                await asyncio.shield(task)
            except asyncio.CancelledError:
                cancelled = True
        task.result()
        if cancelled:
            raise asyncio.CancelledError

    async def _drain(self, run):
        errors = []
        for role in tuple(run.removers):
            try:
                await self._remove(run, role)
            except Exception as exc:
                errors.append(exc)
        if errors:
            raise ExceptionGroup("activity cleanup failed", errors)
        self.run = None

    async def stop(self, run=None):
        async with self.lock:
            if run is not None:
                self._require(run)
            if self.run:
                await self._stop(self.run)
            return self.snapshot() if not self.retiring() else {}

    def _require(self, run, target=None):
        current = self.run
        if not current or current.closing or current.id != run:
            raise ValueError("场景已结束或已经切换")
        if target and target not in current.removers:
            raise ValueError("本场没有该活动")
        return current

    async def control(self, run, target, action):
        async with self.lock:
            current = self._require(run, target)
            await self._change(current, target, action)
            if target == "game":
                current.manual_hold = action in ("pause", "stop")
            if target == "host" and action in ("stop", "pause"):
                self._retract(current)
            return self.snapshot()

    async def _change(self, run, target, action):
        if action in ("start", "resume") and run.used[target] >= run.options.turns:
            raise ValueError("已到本场轮数上限，请停止并重新启动场景")
        if action in ("start", "resume") and self.actions.blocked():
            raise ValueError("请先核对结果未知的操作")
        ops = {
            "start": self.activities.start,
            "stop": self.activities.stop,
            "pause": self.activities.pause,
            "resume": self.activities.resume,
        }
        await ops[action](run.key(target))

    async def adjust_game(self, action):
        run = self.run
        if (
            not run
            or run.closing
            or run.manual_hold
            or "game" not in run.removers
            or self.lock.locked()
        ):
            return
        state = self.activities.view(run.key("game")).state
        allowed = {
            State.RUNNING: ("pause", "stop"),
            State.PAUSED: ("resume", "stop"),
            State.FINISHED: ("start",),
            State.STOPPED: ("start",),
        }
        if (
            action in allowed.get(state, ())
            and run.used["game"] < run.options.turns
            and not self.actions.blocked()
        ):
            await self._change(run, "game", action)

    def message(self, run, target, text):
        current = self._require(run, target)
        if not self.activities.send(current.key(target), Notice(text, Mode.STEER, "operator")):
            raise ValueError("活动已结束，请先启动活动")
        return self.snapshot()

    def confirm(self, resource):
        self.actions.confirm(resource)
        return self.snapshot()

    def record(self, source, message):
        if self.run and not self.run.closing:
            self.run.lines.append({"source": source, "text": message})

    async def say(self, message, mood):
        run = self.run
        if not run or run.closing:
            return
        self.record("host", message)
        run.error = None
        if run.options.speak and self.broadcast:
            try:
                run.spoken.add(self.broadcast.enqueue(message, mood))
                return
            except (RuntimeError, ValueError):
                pass
        if run.options.speak:
            run.error = "播报不可用，已改用字幕。请检查主直播页和队列。"
        self.screens.cast("line", {"text": message})
        if mood != "neutral" and "avatar.perform" in self.available():
            try:
                await self.actions.invoke(
                    Command("avatar", "avatar.perform", {"mood": mood, "duration": 2})
                )
            except Exception:
                run.error = "本次表情未能执行，请检查表演工具。"

    async def close(self):
        async with self.lock:
            if self.run:
                await self._stop(self.run)
