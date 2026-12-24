"""Bind one session, model and capability set to a scheduled program."""

import asyncio
from dataclasses import replace

from feina.contracts.activity import Next, Notice
from feina.contracts.agent import Harness, LoopBuilder, Model, Prompt
from feina.contracts.cognition import Actions, Command


class Scope:
    def __init__(
        self, model: Model, actions: Actions, resources: dict[str, str], context, model_id, guard
    ):
        self.model = model
        self.actions = actions
        self.resources = dict(resources)
        self.context = context
        self.model_id = model_id
        self.guard = guard

    async def decide(self, prompt: Prompt):
        prompt = replace(
            prompt,
            tools=frozenset(self.resources),
            system=self.context() + prompt.system,
            model_id=self.model_id,
        )
        self.guard()
        reply = await self.model.decide(prompt)
        self.guard()
        if any(c.name not in self.resources for c in reply.calls):
            raise PermissionError("activity tool outside allowed set")
        return reply

    async def invoke(self, name, args, *, manual=False):
        self.guard()
        if manual or name not in self.resources:
            raise PermissionError("activity tool outside allowed set")
        return await self.actions.invoke(Command(self.resources[name], name, args))


def line(note: Notice):
    return f"[{note.source}] {note.text}"


class AgentProgram:
    def __init__(
        self,
        harness: Harness,
        builder: LoopBuilder,
        model: Model,
        actions: Actions,
        *,
        resources,
        system,
        context,
        task,
        decide,
        max_calls=6,
        model_id="",
        guard=lambda: None,
    ):
        scope = Scope(model, actions, resources, context, model_id, guard)
        self.session = harness.open(system=system, loop=builder(scope, scope), max_calls=max_calls)
        self.task = task
        self.decide = decide

    def steer(self, message):
        return self.session.try_steer(line(message))

    async def step(self, mail: tuple[Notice, ...]) -> Next:
        body = "\n".join(line(n) for n in sorted(mail, key=lambda n: -n.priority))
        try:
            result = await self.session.followup(self.task + "\n" + body[:12000])
        except asyncio.CancelledError:
            self.session.cancel()
            await self.session.settle()
            raise
        return await self.decide(result)

    async def close(self):
        await self.session.close()
