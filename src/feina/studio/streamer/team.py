"""A scene-local directory binds providers to isolated Activity instances."""

import asyncio
from copy import deepcopy
from time import time

from feina.contracts.activity import Activity, Mode, Next, Notice, State
from feina.contracts.agent import BudgetExceeded
from feina.contracts.brain import ActorPorts, Address

from .goals import Goals
from .journal import uid
from .mail import Directory
from .memory import ViewMemory
from .reasoning import Capacity, Reasoner, Superseded
from .speech import Speech
from .tasks import Tasks


class Environment:
    def __init__(self, team, slot, provider, task=None):
        self.team = team
        self.slot = slot
        self.address = team.run.key(slot)
        self.task = task
        self.kind = provider.kind
        self.model = Reasoner(self)

    def ports(self):
        t = self.team

        def checked(operation):
            def call(*args, **kwargs):
                self.check()
                return deepcopy(operation(*args, **kwargs))

            return call

        def send(address, kind, text):
            target = next((s for s, a in t.run.addresses.items() if a == address), None)
            if not target or kind not in ("hint", "topic", "blocked", "retry"):
                raise ValueError("目标已失效或消息类型无效")
            return t.bus.send(self.slot, target, kind, {"text": text[:400]}, ttl=15)

        def result(key):
            task = t.tasks.read(key)
            if not task or task["address"] != self.address or task["expires"] <= time():
                return None
            if task["world"] and task["world"] != t.world:
                return None
            return {k: task[k] for k in ("status", "question", "result", "evidence", "revision")}

        async def decide(system, schema, data):
            self.check()
            if t.options.mode != "model":
                raise PermissionError("排练不调用模型")
            return await self.model.decide(system, schema, deepcopy(data))

        common = dict(
            address=self.address,
            slot=self.slot,
            kind=self.kind,
            task=deepcopy(self.task),
            discover=checked(t.bus.discover),
            ask=self.ask,
            decide=decide,
        )
        if self.task:
            return ActorPorts(**common, complete=checked(self.complete))
        common.update(
            delegate=checked(self.delegate),
            result=checked(result),
            wake=self.wake,
            send=checked(send),
            propose=checked(lambda text: t.goals.propose(self.slot, text)),
        )
        if self.kind == "mind":
            common.update(review=checked(lambda: t.goals.pending), approve=checked(t.goals.decide))
        elif self.kind == "social":
            common.update(speak=checked(lambda text, mood="neutral": t.voice.offer(text, mood)))
        elif self.kind == "focus":
            common.update(
                review=checked(lambda: t.goals.pending),
                activate=checked(t.goals.activate),
                report=checked(lambda text, success: t.goals.outcome(text[:500], bool(success))),
            )
        return ActorPorts(**common)

    def check(self):
        t = self.team
        if not t.active(self.slot) or t.run.key(self.slot) != self.address:
            raise Superseded
        if self.task and (
            t.tasks.active.get(self.task["id"]) is not self.task
            or self.task["expires"] <= time()
            or self.task["address"] != t.run.addresses.get(self.task["requester"])
        ):
            raise Superseded

    def inspect(self, slot):
        self.check()
        if self.kind == "task" or slot not in ("focus", "mind"):
            raise PermissionError("没有读取权限")
        return deepcopy(self.team.world if slot == "focus" else self.team.goals.current)

    def ask(self, slot):
        data = self.inspect(slot)
        return dict(
            snapshot=data,
            records=self.team.bus.read(slot),
            observed_at=self.team.last_observation if slot == "focus" else time(),
        )

    def delegate(self, goal, **kwargs):
        self.check()
        return self.team.tasks.create(self.slot, goal, **kwargs)

    def complete(self, status, text, evidence=()):
        self.check()
        if not self.task:
            raise PermissionError("没有此委托")
        return self.team.tasks.finish(self.task, status, text, evidence)

    def wake(self, reason, seconds):
        self.check()
        if self.task or not 1 <= seconds <= 3600:
            raise ValueError("无效唤醒")
        return self.team.bus.send(
            self.slot,
            self.slot,
            "wake",
            dict(reason=reason[:160], revision=self.team.goals.revision),
            delay=seconds,
        )


class Instance:
    def __init__(self, env, program):
        self.env = env
        self.program = program
        self.errors = 0

    def steer(self, notice):
        session = self.env.model.session
        return bool(
            session and not notice.payload and session.try_steer("[operator] " + notice.text)
        )

    async def step(self, mail):
        env = self.env
        t = env.team
        await t.ready.wait()
        if t.run.closing or t.faulted:
            return Next.finish()
        if t.run.used[env.slot] >= t.options.turns:
            return Next.finish()
        batch = t.bus.pull(env.address)
        if batch:
            t.bus.causes[env.slot] = max(batch, key=lambda e: e.hop)
        extra = tuple(
            Notice(
                m.kind,
                source="inbox",
                payload=m,
                ttl=max(0.01, min(3600, m.expires - time())),
                priority=1,
            )
            for m in batch
            if m.kind != "wake" or m.body["revision"] == t.goals.revision
        )
        inputs = tuple(m for m in mail if m.source != "inbox") + extra
        try:
            if mail and not inputs:
                plan = Next.after(t.options.game_seconds) if env.kind == "focus" else Next.wait()
            else:
                t.run.used[env.slot] += 1
                plan = await self.program.step(inputs)
                self.errors = 0
            for item in batch:
                t.bus.finish(item.id)
            return plan if t.run.used[env.slot] < t.options.turns else Next.finish()
        except Superseded:
            t.bus.log(env.slot, "stale")
            return Next.finish() if env.task else Next.after(0.25)
        except BudgetExceeded:
            t.bus.log(env.slot, "budget")
            if env.task or t.capacity.used.total() >= t.options.max_requests:
                return Next.finish()
            return Next.after(60)
        except Exception as exc:
            self.errors += 1
            t.bus.log(env.slot, "failure", detail=type(exc).__name__)
            if (
                env.task
                or t.director.blocked()
                or isinstance(exc, PermissionError)
                or self.errors >= 3
            ):
                raise
            return Next.after(2**self.errors)
        finally:
            t.bus.causes.pop(env.slot, None)
            t.bus.release(env.address)

    async def close(self):
        try:
            await self.program.close()
        finally:
            await self.env.model.close()


class Team:
    def __init__(self, catalog, run):
        self.run = run
        self.catalog = catalog
        self.director = catalog.director
        self.options = run.options
        self.db = catalog.db
        self.bus = Directory(run, self.director.activities, self.db)
        self.memory = ViewMemory(self)
        self.goals = Goals(self)
        self.voice = Speech(self)
        self.capacity = Capacity(self.options)
        self.tasks = Tasks(self)
        self.ready = asyncio.Event()
        self.holds = set()
        self.writing = set()
        self.world = {}
        self.world_identity = ""
        self.pump = None
        self.faulted = False
        self.next_cleanup = time() + 3600
        self.instances = {}
        self.replay = None
        self.round = 1

        self.traffic = {"incoming": 0, "merged": 0, "dropped": 0, "gifts": 0}
        self.last_observation = 0
        self.route = self.director.store["text"]
        self.profile = self.director.store["profile"]

    def has(self, slot):
        return slot in self.run.removers

    def active(self, slot):
        return (
            self.ready.is_set()
            and not self.faulted
            and not self.run.closing
            and not self.director.retiring()
            and self.director.run is self.run
            and self.has(slot)
            and slot not in self.holds
            and self.director.activities.view(self.run.key(slot)).state == State.RUNNING
        )

    def observe_world(self, value, changed=False):
        if value and isinstance(value, dict):
            world = {
                k: deepcopy(value[k])
                for k in (
                    "revision",
                    "location",
                    "energy",
                    "routes",
                    "status",
                    "supply",
                    "missing",
                    "map",
                )
                if k in value
            }
        else:
            world = {}
        if changed and "revision" not in world:
            world["revision"] = uid()
        if world:
            world["world_id"] = self.run.key("focus") + "/" + self.world_identity
            self.last_observation = time()
            self.world = world
            self.memory.world.append(world)
            self.memory.map_observation(world)

    def observe_chat(self, item, room):
        self.memory.observe(item, room)

    async def add(self, slot, provider, task=None):
        r = self.run
        if r.closing or self.has(slot):
            raise ValueError("活动已关闭或重复")
        address = str(Address(r.id, slot, uid()))
        r.addresses[slot] = address
        r.used.setdefault(slot, 0)
        env = Environment(self, slot, provider, task)
        try:
            program = Instance(env, provider.create(env))
            r.removers[slot] = self.director.activities.register(Activity(address, lambda: program))
            self.bus.providers[slot] = provider
            self.instances[slot] = program
            await self.director.activities.start(address)
        except BaseException:
            if self.has(slot):
                await self.remove(slot)
            else:
                r.addresses.pop(slot, None)
            raise

    async def remove(self, slot):
        r = self.run
        self.holds.add(slot)
        if self.has(slot):
            await self.director._remove(r, slot)
        r.addresses.pop(slot, None)
        self.instances.pop(slot, None)
        self.bus.providers.pop(slot, None)
        self.bus.history.pop(slot, None)
        self.holds.discard(slot)
        if slot.startswith("task-"):
            r.used.pop(slot, None)

    async def open(self):
        for slot, provider in self.catalog.plan(self.options).items():
            await self.add(slot, provider)
        self.director.screens.on_caption = self.voice.shown
        self.ready.set()
        self.pump = asyncio.create_task(self._tick())

    def schedule_round(self, goal, *, supply=False):
        if (
            not self.options.continuous
            or not self.options.game
            or "focus" in self.holds
            or self.goals.current["status"] != "done"
            or self.run.used.get("focus", 0) >= self.options.turns
        ):
            return False
        self.replay = (
            time() + max(3, self.options.game_seconds),
            self.goals.revision,
            goal,
            supply,
        )
        return True

    async def replay_if_due(self):
        if not self.replay or time() < self.replay[0] or self.director.lock.locked():
            return
        _, revision, goal, supply = self.replay
        if (
            self.holds.intersection({"mind", "focus"})
            or self.goals.revision != revision
            or not self.active("mind")
        ):
            self.replay = None
            return
        if (
            self.director.activities.view(self.run.key("focus")).state != State.FINISHED
            or self.director.blocked()
        ):
            return
        async with self.director.lock:
            self.replay = None
            self.goals.current = self.db.put(
                self.run.id,
                "goal",
                "current",
                dict(self.goals.current, text=goal, supply=supply),
                revision,
            )
            await self.control("focus", "start")
            self.bus.log("mind", "next_round", detail=goal)

    async def _tick(self):
        while not self.run.closing:
            try:
                if time() >= self.next_cleanup:
                    self.db.cleanup(self.run.id)
                    self.next_cleanup = time() + 3600
                self.voice.tick()
                self.goals.expire()
                self.bus.deliver()
                await self.tasks.pump()
                await self.replay_if_due()
            except Exception as exc:
                self.faulted = True
                self.run.error = "调度异常，请结束本场并检查存储和插件。" + type(exc).__name__
                self.holds.update(self.run.removers)
                self.replay = None
                self.voice.withdraw()
                self.bus.log("service", "scheduler_failed", detail=type(exc).__name__)
                return
            await asyncio.sleep(0.08)

    async def control(self, slot, action):
        if self.faulted and action in ("start", "resume"):
            raise ValueError("调度已停止，请结束本场")
        if slot.startswith("task-"):
            raise ValueError("请使用委托管理")
        if action in ("stop", "pause"):
            if slot in ("mind", "focus"):
                self.replay = None
            self.holds.add(slot)
            if slot == "social":
                self.voice.withdraw()
            if slot in ("focus", "mind"):
                self.goals.reject("operator_hold")
        if action == "start":
            if self.director.activities.view(self.run.key(slot)).state in (
                State.RUNNING,
                State.PAUSED,
            ):
                raise ValueError("活动未停止")
            if self.director.blocked() or self.run.used[slot] >= self.options.turns:
                raise ValueError("请核对操作或本场额度")
            provider = self.bus.providers[slot]
            await self.remove(slot)
            if slot == "focus":
                self.world = {}
                self.world_identity = ""
                self.last_observation = 0
                self.round += 1
                self.memory.world.clear()
                self.goals.current = self.db.put(
                    self.run.id,
                    "goal",
                    "current",
                    dict(self.goals.current, status="active"),
                    self.goals.revision,
                )
            await self.add(slot, provider)
        else:
            await self.director._change(self.run, slot, action)
            if action == "resume":
                self.holds.discard(slot)
                self.director.activities.send(
                    self.run.key(slot), Notice("重新观察环境", Mode.PROACTIVE, "resume")
                )

    async def close(self):
        if self.pump:
            self.pump.cancel()
            await asyncio.gather(self.pump, return_exceptions=True)
        self.director.screens.on_caption = None
        self.voice.withdraw()
        for item in list(self.tasks.active.values()):
            self.tasks.finish(item, "cancelled")
        self.bus.close()
        self.db.end(self.run.id)
        for slot in reversed(tuple(self.run.removers)):
            await self.remove(slot)

    def records(self, offset=0):
        if not 0 <= offset <= 1000000:
            raise ValueError("无效的记忆位置")
        rows = self.db.recall(self.memory.owner, limit=21, offset=offset)
        return dict(
            memories=[
                {k: row[k] for k in ("id", "value", "kind", "created", "expires")}
                for row in rows[:20]
            ],
            more_records=len(rows) > 20,
        )

    def snapshot(self):
        return dict(
            goal=self.goals.current,
            proposal=self.goals.pending,
            agents=self.bus.discover(),
            tasks=self.tasks.summary(),
            usage=self.capacity.stats(),
            messages=list(self.bus.traces)[:25],
            speech=list(self.voice.recent),
            world=self.world,
            commitments=self.goals.outstanding(),
            **self.records(),
            waiting=len(self.bus.retries),
            traffic=dict(self.traffic),
            round=self.round,
            next_round=self.replay[0] if self.replay else None,
            holds=sorted(self.holds),
        )
