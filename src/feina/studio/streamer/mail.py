"""Only public summaries are discoverable. The reliable mailbox survives scheduler pressure."""

import json
from collections import defaultdict, deque
from copy import deepcopy
from time import time

from feina.contracts.activity import Mode, Notice, State
from feina.contracts.brain import Envelope

from .journal import encode, uid

# Control plane messages (decisions and results) have a single trusted producer.
ROUTES = {
    ("mind", "focus"): {"offer", "retry"},
    ("mind", "social"): {"topic"},
    ("social", "mind"): {"proposal"},
    ("focus", "mind"): {"blocked", "proposal"},
    ("social", "focus"): {"hint"},
}


class Directory:
    def __init__(self, run, activities, journal):
        self.run = run
        self.scheduler = activities
        self.journal = journal
        self.db = journal.db
        self.providers = {}
        self.history = defaultdict(lambda: deque(maxlen=20))
        self.traces = deque(maxlen=80)
        self.dependencies = {}
        self.pending = {}
        self.retries = {}
        self.scheduled = set()
        self.causes = {}

    def log(self, role, event, trace="", detail=""):
        self.traces.appendleft(
            dict(at=time(), role=role, event=event, trace=trace, detail=detail[:160])
        )

    def discover(self, capability=""):
        items = []
        for slot, provider in self.providers.items():
            if (
                slot not in self.run.removers
                or capability
                and capability not in provider.capabilities
            ):
                continue
            address = self.run.key(slot)
            state = self.scheduler.view(address).state
            if state in (State.RUNNING, State.PAUSED):
                items.append(
                    dict(
                        slot=slot,
                        address=address,
                        provider=provider.name,
                        kind=provider.kind,
                        state=state,
                        capabilities=provider.capabilities,
                    )
                )
        return items

    def resolve(self, capability, slot=None):
        matches = [r for r in self.discover(capability) if slot is None or r["slot"] == slot]
        if len(matches) != 1:
            raise ValueError("能力不可用或需要指定目标实例")
        return matches[0]["address"]

    def wait_for(self, source, target):
        current = target
        while current != source:
            if current not in self.dependencies:
                self.dependencies[source] = target
                return
            current = self.dependencies[current]
        raise ValueError("不能循环等待")

    def remember(self, slot, summary, version):
        self.history[slot].append(dict(summary=summary[:500], revision=version, at=time()))

    def read(self, slot, limit=3):
        return deepcopy(list(self.history.get(slot, ()))[-max(1, min(10, limit)) :])

    def send(self, source, target, kind, body, *, cause=None, key="", trace="", ttl=30, delay=0):
        if self.run.closing or target not in self.run.removers:
            return None
        if source != "service":
            if source not in self.run.removers:
                raise PermissionError("发送实例已撤销")
            pair = (self.providers[source].kind, self.providers[target].kind)
            if pair[0] == "task":
                if kind != "question" or target != self.run.team.tasks.requester(source):
                    raise PermissionError("委托只能向请求方追问")
            elif source == target and kind == "wake":
                pass
            elif kind not in ROUTES.get(pair, ()):
                raise PermissionError("消息不在角色权限内")
        cause = cause or self.causes.get(source)
        if cause and cause.target != self.run.key(source):
            raise PermissionError("不能引用其他实例的消息")
        hop = cause.hop + 1 if cause else 1
        if hop > 3 and kind not in ("result", "decision", "cancel", "correction", "question"):
            self.log(source, "hop_limit", cause.trace)
            return None
        if kind == "wake" and len(self.scheduled) >= 16:
            self.log(source, "wake_limit")
            return None
        mid = key or uid()
        trace = trace or (cause.trace if cause else mid)
        now = time()
        recipient = self.run.key(target)
        sender = self.run.key(source) if source != "service" else source
        saved = self.db.execute(
            "INSERT OR IGNORE INTO mail VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (
                mid,
                self.run.id,
                recipient,
                sender,
                kind,
                encode(body),
                trace,
                cause.id if cause else "",
                hop,
                now + delay + ttl,
                "pending",
            ),
        )
        if not saved.rowcount:
            return mid
        self.retries.setdefault(mid, now + delay)
        if delay:
            self.scheduled.add(mid)
        self.log(source, kind, trace, target)
        return mid

    def deliver(self):
        now = time()
        for mid, due in tuple(self.retries.items()):
            if due > now:
                continue
            row = self.db.execute(
                "SELECT * FROM mail WHERE run=? AND id=? AND state IN ('pending','received')",
                (self.run.id, mid),
            ).fetchone()
            if not row:
                self.retries.pop(mid, None)
                continue
            if row["expires"] <= now or row["recipient"] not in self.run.addresses.values():
                self.finish(mid, "expired")
                continue
            if mid in self.pending:
                continue
            self.scheduled.discard(mid)
            message = Notice(
                row["kind"],
                Mode.PASSIVE if row["kind"] == "hint" else Mode.PROACTIVE,
                "inbox",
                mid,
                min(row["expires"] - now, 3600),
                1.0,
                payload=mid,
            )
            self.scheduler.send(row["recipient"], message)
            self.retries[mid] = now + 1

    def pull(self, address):
        now = time()
        items = []
        for r in self.db.execute(
            "SELECT * FROM mail WHERE run=? AND recipient=? AND state IN ('pending','received') AND expires>? ORDER BY rowid",
            (self.run.id, address, now),
        ):
            if self.retries.get(r["id"], 0) > now and r["id"] in self.scheduled:
                continue
            env = Envelope(
                r["id"],
                address,
                r["sender"],
                r["kind"],
                json.loads(r["body"]),
                r["trace"],
                r["cause"],
                r["hop"],
                r["expires"],
            )
            items.append(env)
            self.pending[env.id] = address
            self.db.execute("UPDATE mail SET state='received' WHERE id=?", (env.id,))
            if len(items) >= 10:
                break
        return items

    def finish(self, mid, state="resolved"):
        self.db.execute("UPDATE mail SET state=? WHERE id=? AND run=?", (state, mid, self.run.id))
        self.pending.pop(mid, None)
        self.retries.pop(mid, None)
        self.scheduled.discard(mid)

    def release(self, address):
        for mid, recipient in tuple(self.pending.items()):
            if recipient == address:
                del self.pending[mid]

    def close(self):
        self.db.execute(
            "UPDATE mail SET state='cancelled',body='{}' WHERE run=? AND state IN ('pending','received')",
            (self.run.id,),
        )
        self.retries.clear()
        self.pending.clear()
        self.scheduled.clear()
        self.dependencies.clear()
