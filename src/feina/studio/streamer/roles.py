"""Official policies for independent intent, conversation and focused activity."""

from time import time
from typing import Literal

from pydantic import Field

from feina.avatar import Mood
from feina.config import Record
from feina.contracts.activity import Mode, Next
from feina.contracts.brain import Envelope
from feina.contracts.cognition import Signal
from feina.studio.roles import GameReply

from .stars import Expedition


class MindReply(Record):
    decision: Literal["continue", "change", "accept", "reject", "defer", "rest", "end"] = "continue"
    goal: str = Field(default="", max_length=500)
    topic: str = Field(default="", max_length=300)
    research: str = Field(default="", max_length=300)
    wake: int = Field(default=0, ge=0, le=3600)


class FocusReply(GameReply):
    research: str = Field(default="", max_length=300)


class Feasibility(Record):
    ready: bool
    reason: str = Field(default="", max_length=240)


class SocialReply(Record):
    say: str = Field(default="", max_length=350)
    mood: Mood = "neutral"
    propose: str = Field(default="", max_length=350)
    promise: str = Field(default="", max_length=160)
    research: str = Field(default="", max_length=350)
    compare_route: bool = False
    ask_focus: str = Field(default="", max_length=220)
    hint: str = Field(default="", max_length=250)
    claim: Literal["chat", "plan", "promise", "prediction", "outcome"] = "chat"


class Role:
    def __init__(self, env):
        self.env = env
        self.t = env.team
        self.started = False

    def context(self, mail):
        t = self.t
        inputs = []
        for n in mail:
            if isinstance(n.payload, Envelope):
                msg = n.payload
                data = msg.body
                if msg.kind in ("result", "question"):
                    task = t.tasks.read(data["id"])
                    if not task or task["address"] != self.env.address:
                        continue
                    if msg.kind == "result" and task["world"] and task["world"] != t.world:
                        continue
                    data = {k: task[k] for k in ("status", "result", "evidence", "question")}
                inputs.append(
                    dict(
                        source=msg.sender.split("/")[-2] if "/" in msg.sender else "service",
                        kind=msg.kind,
                        data=data,
                    )
                )
            else:
                entry = dict(source=n.source, text=n.text[:700])
                if n.source == "chat" and self.env.kind == "social":
                    entry["preferred_name"] = t.memory.contact(getattr(n.payload, "id", ""))
                inputs.append(entry)
        return dict(
            role=self.env.kind,
            goal=t.goals.current,
            world=t.world,
            events=inputs[:12],
            memory=t.memory.context(self.env.kind),
        )

    def research(self, text, trace="", kind="research", attempt=0):
        try:
            return self.env.delegate(
                text,
                kind=kind,
                trace=trace,
                attempt=attempt,
                request_key=f"{trace}/{attempt}/{kind}" if trace else "",
            )
        except ValueError:
            self.t.bus.log(self.env.slot, "task_unavailable")
            return None

    async def close(self):
        await self.env.model.close()


class Mind(Role):
    async def step(self, mail):
        t = self.t
        review = t.options.review_seconds
        p = t.goals.pending
        # A timer is a cheap progress check, not a recurring prompt.
        progress = (t.goals.revision, t.world.get("revision"))
        if not mail and self.started:
            if progress != self.previous or not t.active("focus") or self.checked:
                self.previous = progress
                self.checked = (
                    False if progress != getattr(self, "last_stall", None) else self.checked
                )
                return Next.after(review)
            self.last_stall = progress
            self.checked = True
        else:
            self.checked = False
        self.previous = progress
        self.started = True
        if mail and all(
            isinstance(m.payload, Envelope) and m.payload.kind == "decision" for m in mail
        ):
            return Next.after(review)
        if p and p["state"] == "offered":
            return Next.after(review)
        if t.options.mode == "rehearsal":
            for n in mail:
                if n.source == "operator" and not p:
                    p = t.goals.propose("mind", n.text, supply="补给" in n.text)
            if p:
                t.goals.decide(p["id"], True)
            if t.goals.current["status"] == "done":
                if not t.replay and not t.schedule_round(
                    "绕道补给站，留有余量返航" if t.round % 2 else "不补给挑战",
                    supply=bool(t.round % 2),
                ):
                    t.bus.log("mind", "rest", detail="本局完成，等待下一局")
            return Next.after(review)
        data = self.context(mail)
        data["proposal"] = p
        data["can_repeat"] = t.options.continuous and t.options.game
        data["round"] = t.round
        data["activities"] = [
            {k: item[k] for k in ("slot", "kind", "capabilities", "state")}
            for item in t.bus.discover()
            if item["kind"] != "task"
        ]
        data["trigger"] = "events" if mail else "opening_or_stall"
        reply = await self.env.model.decide(
            '你是主播的 Mind，独立权衡当前兴趣、履约、进展和切换代价。对 proposal 必须明确 accept、reject 或 defer。无观众时自主推进，不重复换目标。可给 Social 分享话题，可委托只读调查。已完成且 can_repeat 时用 change 和新目标开始下一局，否则休息。返回 {"decision":"continue|change|accept|reject|defer|rest|end","goal":"新目标","topic":"话题","research":"调查","wake":0}',
            MindReply,
            data,
        )
        if p is not t.goals.pending:
            return Next.after(0.2)
        if p:
            if reply.decision == "defer":
                self.env.wake("复查未决提案", min(10, reply.wake or 5))
            else:
                t.goals.decide(p["id"], reply.decision == "accept")
        elif reply.decision == "change" and reply.goal and t.goals.current["status"] == "done":
            t.schedule_round(reply.goal)
        elif reply.decision == "change" and reply.goal and time() - t.goals.last_change >= 10:
            new = t.goals.propose("mind", reply.goal)
            if new:
                t.goals.decide(new["id"], True)
        elif reply.decision == "end":
            t.goals.outcome("主播主动结束当前目标", False)
        elif reply.decision == "continue" and any(
            isinstance(n.payload, Envelope) and n.payload.kind == "blocked" for n in mail
        ):
            # One retry per observed state, even when the model keeps choosing continue.
            if getattr(self, "retried", None) != progress:
                self.retried = progress
                t.bus.send("mind", "focus", "retry", {"reason": "重新观察一次"})
            else:
                t.bus.log("mind", "awaiting_intervention", detail="游戏环境没有变化")
        if reply.topic:
            t.bus.send("mind", "social", "topic", {"text": reply.topic}, ttl=20)
        if reply.research and not any(
            isinstance(n.payload, Envelope) and n.payload.kind in ("result", "question")
            for n in mail
        ):
            self.research(reply.research)
        if reply.wake and reply.decision != "defer":
            self.env.wake("复查进展", max(5, reply.wake))
        return Next.after(review)


class Social(Role):
    async def step(self, mail):
        t = self.t
        now = time()
        idle = Next.after(t.options.idle_seconds) if t.options.idle_seconds else Next.wait()
        if self.started and not mail:
            if self.last_world == t.world.get("revision") and self.last_instance == t.world.get(
                "world_id"
            ):
                t.bus.log("social", "no_new_topic")
                return idle
        opening = not self.started
        self.started = True
        self.last_world = t.world.get("revision")
        self.last_instance = t.world.get("world_id")
        relevant = []
        for n in sorted(mail, key=lambda m: -m.priority):
            if n.expired:
                continue
            msg = n.payload
            if isinstance(msg, Envelope) and msg.kind == "result":
                task = t.tasks.read(msg.body["id"])
                if (
                    not task
                    or task["address"] != self.env.address
                    or task["expires"] <= time()
                    or task["status"] != "succeeded"
                ):
                    continue
                if task["world"] and task["world"] != t.world:
                    t.bus.log("social", "stale_result", task["trace"])
                    if not task["attempt"] and t.world.get("status") == "playing":
                        self.research(task["goal"], task["trace"], task["kind"], 1)
                    continue
            relevant.append(n)
        if not relevant and mail:
            return idle
        if t.options.mode == "rehearsal":
            self.offline(relevant, opening)
            return idle
        event_id = next(
            (
                (
                    n.payload.trace
                    if isinstance(n.payload, Envelope)
                    else getattr(n.payload, "id", "")
                )
                for n in relevant
                if n.payload
            ),
            "",
        )
        ctx = self.context(relevant)
        ctx["opening"] = opening
        ctx["focus_history"] = t.bus.read("focus")
        ctx["available_workers"] = t.catalog.names("task")
        reply = await self.env.model.decide(
            '你是 Social，主播唯一的对外表达者。主动聊天或简短自然地解说，也可沉默。不能将提案当成决定，不得声称尚未完成的事情。承诺先提案，行动结论必须有依据。查询已做过的操作原因用 ask_focus。需要调查时填 research。星图中计算经补给站回港的能量，另填 compare_route=true。返回 {"say":"","mood":"neutral","propose":"目标建议","promise":"希望承诺的内容","research":"","ask_focus":"","hint":"局部建议","claim":"chat|plan|promise|prediction|outcome"}。所有可选字段没有内容时留空。',
            SocialReply,
            ctx,
        )
        if time() - now > 15 or relevant and all(n.expired for n in relevant):
            t.bus.log("social", "topic_expired")
            return idle
        if (reply.propose or reply.promise) and not any(
            isinstance(n.payload, Envelope) and n.payload.kind == "decision" for n in relevant
        ):
            t.goals.propose(
                "social", reply.propose or reply.promise, promise=reply.promise, trace=event_id
            )
        if reply.hint:
            t.bus.send("social", "focus", "hint", dict(text=reply.hint), ttl=10)
        if (reply.research or reply.ask_focus) and not any(
            isinstance(n.payload, Envelope) and n.payload.kind in ("result", "question")
            for n in relevant
        ):
            if not self.research(
                reply.ask_focus or reply.research,
                event_id,
                "inquiry"
                if reply.ask_focus
                else "route.compare"
                if reply.compare_route
                else "research",
            ):
                return idle
        confirmed = next(
            (
                n.payload.body
                for n in relevant
                if isinstance(n.payload, Envelope)
                and n.payload.kind == "decision"
                and n.payload.body.get("status") == "active"
                and n.payload.body["revision"] == t.goals.revision
            ),
            None,
        )
        if confirmed and confirmed["promise"]:
            t.voice.offer(
                "说好了，" + confirmed["promise"],
                reply.mood,
                promise=confirmed["id"],
                trace=event_id,
            )
        elif (
            reply.claim == "promise"
            or reply.promise
            or reply.propose
            or reply.claim == "plan"
            and (not confirmed or "focus" in t.holds)
        ):
            t.bus.log("social", "pending_approval")
        elif reply.claim == "outcome" and t.goals.current["status"] != "done":
            t.bus.log("social", "missing_evidence")
        elif reply.say:
            if (
                any(word in reply.say for word in ("我去查", "我来查", "正在查"))
                and not reply.research
            ):
                t.bus.log("social", "missing_receipt")
                return idle
            if reply.claim == "prediction" and (
                self.last_world is None
                or self.last_world != t.world.get("revision")
                or self.last_instance != t.world.get("world_id")
            ):
                t.bus.log("social", "world_changed")
            else:
                t.voice.offer(
                    reply.say,
                    reply.mood,
                    world=self.last_world if reply.claim != "chat" else None,
                    trace=event_id,
                )
        else:
            t.bus.log("social", "silence")
        return idle

    def offline(self, mail, opening):
        t = self.t
        say = (
            "星图挑战开始，看看能不能不补给就回港！"
            if t.options.game
            else "大家好，今天想聊点什么？"
        )
        if not opening:
            say = ""
        trace = ""
        mood = "happy"
        for n in reversed(mail):
            trace = (
                n.payload.trace if isinstance(n.payload, Envelope) else getattr(n.payload, "id", "")
            )
            if n.source in ("chat", "operator"):
                if "补给" in n.text and t.has("focus"):
                    t.goals.propose("social", "经补给站收齐星图后回港", supply=True, trace=trace)
                    job = self.research("计算经过补给站回港的能量", trace, "route.compare")
                    say = "我先算算这趟划不划算。" if job else "我看看还能不能改道。"
                elif "为什么" in n.text and t.has("focus"):
                    self.research("解释最近一次行动", trace, "inquiry")
                elif "查" in n.text:
                    say = (
                        "我去查一下。"
                        if self.research("核对当前目标", trace)
                        else "这次没法查资料。"
                    )
                elif "答应" in n.text:
                    t.goals.propose("social", "下局继续挑战", promise="下局继续挑战。", trace=trace)
                    say = "我考虑一下。"
                else:
                    user = t.memory.contact(trace) or n.text.split("：")[0]
                    say = f"{user}，我看到了！" if n.source == "chat" else "收到，我会留意的。"
            elif n.source == "gift":
                say = "谢谢" + n.text.split("：")[0] + "的礼物！"
            elif n.source == "highlight":
                say = n.text
            elif isinstance(n.payload, Envelope):
                data = n.payload.body
                if n.payload.kind == "result":
                    job = t.tasks.read(data["id"])
                    say = job["result"]
                elif (
                    n.payload.kind == "decision"
                    and data.get("status") == "active"
                    and data["revision"] == t.goals.revision
                ):
                    if data["promise"]:
                        t.voice.offer(
                            "说好了，" + data["promise"], mood, promise=data["id"], trace=trace
                        )
                        return
                    if not say:
                        say = "好，咱们调整一下路线！"
        if say:
            t.voice.offer(
                say, mood, world=t.world.get("revision") if "格能量" in say else None, trace=trace
            )


class Focus(Role):
    def __init__(self, env):
        super().__init__(env)
        self.game = Expedition() if self.t.options.mode == "rehearsal" else None
        self.stalled = 0

    async def report(self, text, kind="update", delivery="proactive"):
        t = self.t
        t.bus.remember("focus", text, t.world.get("revision"))
        t.director.record("focus", text)
        if kind in ("critical", "victory", "defeat"):
            t.memory.mood = ("happy" if kind == "victory" else "surprised", time() + 10)
        if delivery != "silent":
            await t.director.perception.publish(
                Signal(
                    "highlight",
                    kind,
                    text,
                    importance=0.9 if kind != "update" else 0.55,
                    scope=t.run.id,
                    delivery=Mode(delivery),
                )
            )

    async def step(self, mail):
        t = self.t
        interval = Next.after(t.options.game_seconds)
        if self.game:
            t.observe_world(dict(self.game.state(), map="stars"))
        if (p := t.goals.pending) and p["state"] == "offered":
            if self.game:
                ready = self.game.status == "playing" and (not p["supply"] or self.game.supply > 0)
            elif t.director.blocked():
                ready = False
            else:
                decision = await self.env.model.decide(
                    '目标切换前只读核对。先重新观察游戏，判断能否安全转向。不得执行动作。返回 {"ready":true,"reason":"判断依据"}',
                    Feasibility,
                    {**self.context(mail), "proposal": p},
                    read_only=True,
                )
                ready = (
                    decision.ready
                    and self.env.model.scope.observed
                    and t.world.get("status") not in ("won", "lost")
                )
                t.bus.log("focus", "feasibility", p["id"], decision.reason)
            t.goals.activate(p["id"], ready)
            return interval
        if t.goals.current["status"] != "active" or "game" in t.director.blocked():
            return Next.wait()
        if self.game:
            g = self.game
            if not self.started:
                self.started = True
                return interval
            target = (
                "补给站"
                if t.goals.current["supply"] and g.supply
                else next((v for v in ("月湾", "碎星带") if v in g.missing), "港口")
            )
            self.env.check()
            t.observe_world(dict(g.fly(target, g.revision), map="stars"))
            if g.status != "playing":
                won = g.status == "won"
                text = f"星图收齐，回港还剩 {g.energy} 格能量！" if won else "能量耗尽，没能返航。"
                t.goals.outcome(text, won)
                await self.report(text, "victory" if won else "defeat")
                return Next.finish()
            await self.report(f"抵达{g.location}，剩余 {g.energy} 格能量。")
            return interval
        before = t.world.get("revision")
        answer = await self.env.model.decide(
            '你是 Focus，自己决定局部策略，每轮先调用只读观察工具，再单独提交最多一次写动作，最后读回核实。遇到已无法执行的目标要报告。只描述核实过的进展。可在 research 填入后台只读调查请求。返回 {"report":"","research":"","next":"continue|wait|finish","event":"update|critical|victory|defeat","delivery":"proactive|passive|silent"}',
            FocusReply,
            self.context(mail),
        )
        scope = self.env.model.scope
        verified = scope.observed and bool(scope.evidence)
        if answer.event == "victory" and t.world.get("status") != "won":
            verified = False
        if answer.event == "defeat" and t.world.get("status") != "lost":
            verified = False
        if (
            answer.research
            and verified
            and answer.next != "finish"
            and not any(
                isinstance(n.payload, Envelope) and n.payload.kind in ("result", "question")
                for n in mail
            )
        ):
            self.research(answer.research)
        if answer.report and verified:
            await self.report(answer.report, answer.event, answer.delivery)
        if answer.next == "finish":
            won = verified and t.world.get("status") == "won"
            if won and not scope.writes and t.round > 1:
                won = False
            t.goals.outcome("活动完成" if won else "活动结束，结果待确认", won)
            return Next.finish()
        if scope.writes and not verified:
            t.run.error = "操作已发出但没有读回结果，请核对游戏状态。"
            t.bus.send("focus", "mind", "blocked", dict(reason="需要重新观察"))
            return Next.wait()
        self.stalled = self.stalled + 1 if before == t.world.get("revision") else 0
        if self.stalled >= 3:
            t.bus.send("focus", "mind", "blocked", dict(reason="连续三轮没有进展"))
            self.stalled = 0
            return Next.wait()
        return interval if answer.next == "continue" else Next.wait()
