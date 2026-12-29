"""Goal decisions are committed only at a Focus safe point. Speech has separate evidence."""

from time import time

from .journal import uid


class Goals:
    def __init__(self, team):
        self.team = team
        self.run = team.run.id
        self.db = team.db
        self.bus = team.bus
        self.pending = None
        self.current = self.db.put(
            self.run,
            "goal",
            "current",
            dict(
                text=team.options.goal if team.options.game else "和观众交流，选择值得分享的话题",
                status="active",
                supply=False,
            ),
        )
        self.last_change = 0

    @property
    def revision(self):
        return self.current["revision"]

    def propose(
        self, source, text, *, supply=False, promise="", cause=None, expected=None, trace=""
    ):
        if expected is not None and expected != self.revision:
            raise ValueError("提案关联的目标已变化")
        if self.pending or not text.strip():
            return None
        with self.db.atomic():
            key = uid()
            item = self.db.put(
                self.run,
                "proposal",
                key,
                dict(
                    text=text[:500],
                    trace=trace or key,
                    supply=supply,
                    promise=promise[:200],
                    base=self.revision,
                    source=source,
                    expires=time() + 25,
                    state="proposed",
                ),
            )
            if source != "mind":
                self.bus.send(
                    source, "mind", "proposal", dict(id=key), cause=cause, trace=item["trace"]
                )
        self.pending = item
        return item

    def decide(self, key, accept):
        p = self.pending
        if not p or key != p["id"] or p["state"] != "proposed":
            return False
        if not accept or p["expires"] <= time() or p["base"] != self.revision:
            return self.reject("rejected")
        if self.team.has("focus"):
            if not self.team.active("focus"):
                return self.reject("operator_hold")
            with self.db.atomic():
                self.pending = self.db.put(
                    self.run, "proposal", key, dict(p, state="offered"), p["revision"]
                )
                self.bus.send("mind", "focus", "offer", {"id": key}, trace=p["trace"])
            return True
        return self.activate(key)

    def activate(self, key, ready=True):
        p = self.pending
        if not p or key != p["id"]:
            return False
        t = self.team
        if t.has("focus") and p["state"] != "offered":
            return False
        if (
            not ready
            or p["expires"] <= time()
            or p["base"] != self.revision
            or t.holds.intersection({"mind", "focus"})
            or t.writing
            or t.run.closing
        ):
            return self.reject("stale_or_blocked")
        with self.db.atomic():
            goal = self.db.put(
                self.run,
                "goal",
                "current",
                dict(text=p["text"], supply=p["supply"], status="active"),
                p["base"],
            )
            self.db.put(self.run, "proposal", key, dict(p, state="active"), p["revision"])
            for previous in self.outstanding():
                saved = self.db.get(t.memory.owner, "promise", previous["id"])
                if (
                    saved["run"] == self.run
                    and saved["goal"] == self.revision
                    and saved["status"] == "public"
                ):
                    self.db.put(
                        t.memory.owner,
                        "promise",
                        saved["id"],
                        dict(saved, status="explain"),
                        saved["revision"],
                    )
                    self.bus.send(
                        "service",
                        "social",
                        "correction",
                        {"reason": "计划已变化，请解释原约定", "promise": saved["text"]},
                    )
            if p["promise"]:
                self.db.put(
                    t.memory.owner,
                    "promise",
                    key,
                    dict(text=p["promise"], status="planned", goal=goal["revision"], run=self.run),
                    0,
                )
            for target in ["social", "mind"]:
                self.bus.send(
                    "service",
                    target,
                    "decision",
                    dict(id=key, status="active", revision=goal["revision"], promise=p["promise"]),
                    trace=p["trace"],
                )
        self.current = goal
        self.pending = None
        self.last_change = time()
        self.bus.log("mind", "goal_active", p["trace"], goal["text"])
        return True

    def reject(self, reason):
        if p := self.pending:
            with self.db.atomic():
                self.db.put(self.run, "proposal", p["id"], dict(p, state=reason), p["revision"])
                self.bus.send(
                    "service",
                    "social",
                    "decision",
                    dict(id=p["id"], status=reason),
                    trace=p["trace"],
                )
            self.pending = None
        return False

    def outstanding(self):
        return [
            dict(id=x["id"], text=x["text"], status=x["status"], revision=x["revision"])
            for x in self.db.commitments(self.team.memory.owner)
        ]

    def confirmed(self, key, utterance):
        owner = self.team.memory.owner
        p = self.db.get(owner, "promise", key)
        if p and p["run"] == self.run and p["status"] == "planned":
            self.db.put(
                owner,
                "promise",
                key,
                dict(
                    p,
                    status="public" if p["goal"] == self.revision else "explain",
                    utterance=utterance,
                ),
                p["revision"],
            )

    def outcome(self, summary, success):
        if self.current["status"] != "active":
            return
        t = self.team
        with self.db.atomic():
            self.current = self.db.put(
                self.run,
                "goal",
                "current",
                dict(self.current, status="done" if success else "blocked"),
                self.revision,
            )
            self.bus.send("service", "mind", "outcome", {"summary": summary, "success": success})
            t.memory.episode(summary)

    def expire(self):
        if self.pending and self.pending["expires"] <= time():
            self.reject("expired")
