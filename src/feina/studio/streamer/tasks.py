"""Versioned per-run commissions. A request can outlive its current worker."""

import asyncio
from hashlib import sha256
from time import time
from typing import Literal

from pydantic import Field

from feina.config import Record
from feina.contracts.activity import Next, State

from .journal import encode, uid
from .stars import compare

FINAL = {"succeeded", "blocked", "failed", "expired", "cancelled"}


class Tasks:
    def __init__(self, team):
        self.t = team
        self.db = team.db
        self.run = team.run.id
        self.active = {}
        self.workers = {}
        self.charges = {}
        self.snapshots = {}
        self.asked = []
        self.lock = asyncio.Lock()

    def requester(self, slot):
        return self.active[slot[5:]]["requester"]

    def read(self, key):
        return self.db.get(self.run, "task", key)

    def create(
        self, requester, goal, *, kind="research", request_key="", deadline=45, attempt=0, trace=""
    ):
        t = self.t
        if (
            not t.active(requester)
            or requester.startswith("task-")
            or not goal.strip()
            or not 1 <= deadline <= 3600
        ):
            raise ValueError("无效委托或请求方")
        provider = t.options.task_provider if kind == "research" else kind
        if provider in ("inquiry", "route.compare") and kind != provider:
            raise ValueError("专用委托不能用作通用调查")
        spec = t.catalog.resolve(provider)
        if spec.kind != "task":
            raise ValueError("未注册该委托类型")
        address = t.run.key(requester)
        key = sha256(encode([address, request_key or uid()]).encode()).hexdigest()[:24]
        if prev := self.read(key):
            if prev["goal"] != goal[:500] or prev["provider"] != provider or prev["kind"] != kind:
                raise ValueError("委托键冲突")
            return prev
        if len(self.active) >= 32 or t.run.closing:
            raise ValueError("委托已满或场次已关闭")
        now = time()
        if kind == "inquiry":
            if requester not in ("mind", "social") or not t.active("focus"):
                raise ValueError("没有可询问的活动")
            self.asked = [ts for ts in self.asked if now - ts < 60]
            if len(self.asked) >= 6:
                raise ValueError("询问过于频繁")
            self.asked.append(now)
            self.snapshots[key] = t.instances[requester].env.ask("focus")
        item = self.db.put(
            self.run,
            "task",
            key,
            dict(
                requester=requester,
                address=address,
                goal=goal[:500],
                provider=provider,
                kind=kind,
                acceptance={"inquiry": "focus.summary", "route.compare": "star-map/v1"}.get(
                    kind, "verified-source"
                ),
                created=now,
                expires=now + deadline,
                attempt=attempt,
                trace=trace or key,
                status="queued",
                world=dict(t.world)
                if requester == "focus" or kind in ("route.compare", "inquiry")
                else {},
                question="",
                question_id="",
                answer="",
                result="",
                evidence=[],
                charged=0,
            ),
            0,
        )
        self.active[key] = item
        t.bus.log(requester, "accepted", item["trace"], provider)
        return item

    def update(self, item, **changes):
        if item["status"] in FINAL:
            raise ValueError("委托已结束")
        record = self.db.put(self.run, "task", item["id"], {**item, **changes}, item["revision"])
        if record["status"] == "waiting_input":
            self.t.bus.wait_for("task-" + record["id"], record["requester"])
        else:
            self.t.bus.dependencies.pop("task-" + record["id"], None)
        if record["status"] not in FINAL:
            self.active[record["id"]] = record
        return record

    def charge(self, slot):
        key = slot[5:]
        self.charges[key] = self.charges.get(key, 0) + 1
        if self.charges[key] > 8:
            raise ValueError("任务预算已满")

    def finish(self, item, status, result="", evidence=()):
        if status not in FINAL:
            raise ValueError("无效终态")
        t = self.t
        key = item["id"]
        if status == "succeeded":
            if item["expires"] <= time():
                status, result, evidence = "expired", "", ()
            elif (
                not result.strip()
                or not evidence
                or not all(isinstance(e, str) and e.strip() for e in evidence)
                or item["acceptance"] != "verified-source"
                and item["acceptance"] not in evidence
            ):
                status, result, evidence = "blocked", "缺少可核验的完成凭据", ()
        with self.db.atomic():
            record = self.update(
                item,
                status=status,
                result=result[:800],
                evidence=list(evidence)[:12],
                charged=self.charges.get(key, 0),
                answer="",
                question_id="",
                question="",
            )
            if item["address"] == t.run.addresses.get(item["requester"]) and not t.run.closing:
                t.bus.send(
                    "service",
                    item["requester"],
                    "result",
                    dict(id=key, revision=record["revision"]),
                    key="result-" + key,
                    trace=item["trace"],
                    ttl=max(1, min(60, item["expires"] - time())),
                )
        self.active.pop(key, None)
        self.charges.pop(key, None)
        self.snapshots.pop(key, None)
        t.bus.log(item["requester"], status, item["trace"], key)
        return record

    def change(self, key, revision, action, text="", question_id=""):
        item = self.active.get(key)
        if not item or item["revision"] != revision:
            raise ValueError("委托已变化或结束")
        if action == "cancel":
            return self.finish(item, "cancelled")
        if not text or item["expires"] <= time():
            raise ValueError("缺少内容或任务超时")
        if action == "answer":
            if (
                item["status"] != "waiting_input"
                or not question_id
                or question_id != item["question_id"]
            ):
                raise ValueError("问题已结束或已变更")
            return self.update(item, status="queued", answer=text, question="", question_id="")
        if action == "update":
            return self.update(
                item, status="queued", goal=text[:500], answer="", question="", question_id=""
            )
        raise ValueError("无效操作")

    async def pump(self):
        async with self.lock:
            await self._pump()

    async def _pump(self):
        t = self.t
        for key, rev in tuple(self.workers.items()):
            slot = "task-" + key
            item = self.active.get(key)
            state = t.director.activities.view(t.run.key(slot)).state
            if (
                item
                and item["revision"] == rev
                and state == State.RUNNING
                and item["expires"] > time()
            ):
                continue
            if item and item["revision"] == rev and item["expires"] <= time():
                self.finish(item, "expired")
            elif item and item["revision"] == rev and state in (State.FAILED, State.FINISHED):
                self.finish(item, "failed")
            await t.remove(slot)
            self.workers.pop(key, None)
        for key, item in tuple(self.active.items()):
            if item["expires"] <= time():
                self.finish(item, "expired")
            elif (
                item["address"] != t.run.addresses.get(item["requester"])
                or item["provider"] not in t.catalog.providers
            ):
                self.finish(item, "cancelled")
            elif item["status"] == "sleeping" and time() >= item["wake"]:
                self.update(item, status="queued")
            elif (
                item["status"] == "queued"
                and key not in self.workers
                and len(self.workers) < t.options.task_limit
            ):
                record = self.update(item, status="running")
                try:
                    await t.add("task-" + key, t.catalog.resolve(record["provider"]), record)
                    self.workers[key] = record["revision"]
                except Exception:
                    self.finish(record, "failed")

    def summary(self):
        data = (
            list(self.active.values())
            + [item for item in self.db.recent(self.run, "task", 40) if item["status"] in FINAL][
                :10
            ]
        )
        return [
            {k: v for k, v in item.items() if k not in ("answer", "world", "address")}
            for item in data
        ]


class WorkReply(Record):
    status: Literal["succeeded", "blocked", "waiting_input", "sleeping"]
    result: str = Field(default="", max_length=800)
    question: str = Field(default="", max_length=240)
    wake_seconds: int = Field(default=3, ge=1, le=300)


class Worker:
    def __init__(self, env):
        self.env = env

    async def step(self, mail):
        env = self.env
        t = env.team
        item = env.task
        if item["kind"] == "inquiry":
            frozen = t.tasks.snapshots[item["id"]]
            if not frozen["records"]:
                env.complete("blocked", "暂无已确认的行动记录")
            elif t.options.mode == "rehearsal":
                env.complete("succeeded", frozen["records"][-1]["summary"], ["focus.summary"])
            else:
                reply = await env.model.decide(
                    '你只可根据被授权的行动摘要解释已发生的事。无证据时返回 blocked，不作新决定。返回 {"status":"succeeded|blocked","result":"解释"}',
                    WorkReply,
                    dict(question=item["goal"], facts=frozen),
                )
                ok = reply.status == "succeeded" and reply.result
                env.complete(
                    "succeeded" if ok else "blocked", reply.result or "缺少证据", ["focus.summary"]
                )
        elif item["kind"] == "route.compare":
            result = compare(item["world"])
            evidence = ["star-map/v1", str(item["world"].get("revision"))]
            env.complete(
                "succeeded" if result else "blocked", result or "当前地图缺少可验证的航线", evidence
            )
        elif t.options.mode == "rehearsal":
            env.complete("succeeded", "本地排练已核对当前目标。", ["goal:" + str(t.goals.revision)])
        else:
            reply = await env.model.decide(
                '你负责独立的只读调查。核对资料，证据不足时返回 blocked 或追问。返回 {"status":"succeeded|blocked|waiting_input|sleeping","result":"结论或原因","question":"需补充的问题","wake_seconds":3}',
                WorkReply,
                dict(
                    request=item["goal"],
                    answer=item["answer"],
                    world=item["world"],
                    acceptance=item["acceptance"],
                ),
            )
            env.check()
            if reply.status == "waiting_input" and reply.question:
                with t.db.atomic():
                    pending = t.tasks.update(
                        item, status="waiting_input", question=reply.question, question_id=uid()
                    )
                    t.bus.send(
                        env.slot,
                        item["requester"],
                        "question",
                        {"id": pending["id"], "question_id": pending["question_id"]},
                    )
            elif reply.status == "sleeping":
                t.tasks.update(item, status="sleeping", wake=time() + reply.wake_seconds)
            else:
                evidence = env.model.scope.evidence
                ok = reply.status == "succeeded" and reply.result and evidence
                env.complete(
                    "succeeded" if ok else "blocked",
                    reply.result if ok else "没有可验证的查询结果",
                    evidence,
                )
        return Next.finish()

    async def close(self):
        await self.env.model.close()
