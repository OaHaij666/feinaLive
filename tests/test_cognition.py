import asyncio
import unittest
from dataclasses import replace

from feina.contracts.activity import Activities, Activity, Mode, Next
from feina.contracts.cognition import (
    Actions,
    AttentionPlan,
    Command,
    Perception,
    Preempted,
    Reaction,
    ReflexPlan,
    Route,
    Signal,
)
from feina.contracts.tools import ToolCalls
from feina.kernel import Kernel, Plugin
from feina.plugins.activities import ActivityPlugin
from feina.plugins.cognition import ActionPlugin, AttentionPlugin, PerceptionPlugin, ReflexPlugin
from tests.test_activities import until


class Signals(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.k = await self.enterAsyncContext(Kernel())
        self.mail = []
        self.calls = []
        self.release = asyncio.Event()
        owner = self

        class Tools(Plugin):
            id = "tools"
            provides = (ToolCalls,)

            async def setup(self, ctx):
                ctx.provide(ToolCalls, self)

            async def invoke(self, name, args, *, manual):
                owner.calls.append((name, manual))
                if name == "wait":
                    await owner.release.wait()
                if name == "timeout":
                    raise TimeoutError
                if name == "deny":
                    raise PermissionError

        class Rules(Plugin):
            id = "rules"

            async def setup(self, ctx):
                ctx.hook(ReflexPlan, self.react)
                ctx.hook(
                    AttentionPlan, lambda p: replace(p, routes=(Route("one", Mode.PROACTIVE),))
                )

            def react(self, p):
                return replace(
                    p,
                    choices=(
                        Reaction("look", 1, Command("face", "look"), 5),
                        Reaction("save", 8, Command("game", p.signal.kind), 5, suppress=True),
                    ),
                )

        class Program:
            async def step(self, mail):
                owner.mail.extend(mail)
                return Next.wait()

            async def close(self):
                pass

        for plugin in (
            ActivityPlugin,
            ActionPlugin,
            AttentionPlugin,
            ReflexPlugin,
            PerceptionPlugin,
            Tools,
            Rules,
        ):
            await self.k.load(plugin)
        self.actions = self.k.require(Actions)
        self.p = self.k.require(Perception)
        a = self.k.require(Activities)
        a.register(Activity("one", Program, False))
        await a.start("one")

    async def test_score_cooldown_inhibition_ttl_and_hook_unload(self):
        first = Signal("world", "save", "help")
        await self.p.publish(first)
        await self.p.publish(first)
        self.assertEqual(self.calls, [("save", False)])
        await self.p.publish(Signal("world", "more", "again"))
        await until(lambda: self.mail)
        self.assertEqual(self.calls[-1], ("look", False))
        self.assertEqual([n.text for n in self.mail], ["again"])
        await self.k.disable("rules")
        await self.p.publish(Signal("world", "more", "expired", created=0))
        await self.p.publish(Signal("world", "more", "unrouted"))
        self.assertEqual(len(self.mail), 1)

    async def test_failed_reflex_does_not_suppress(self):
        await self.p.publish(Signal("world", "deny", "help"))
        await until(lambda: self.mail)

    async def test_inflight_and_unknown(self):
        work = asyncio.create_task(self.actions.invoke(Command("game", "wait")))
        await until(lambda: self.calls)
        work.cancel()
        other = asyncio.create_task(self.actions.invoke(Command("game", "next"), priority=99))
        await asyncio.sleep(0.01)
        self.assertEqual(len(self.calls), 1)
        self.release.set()
        with self.assertRaises(asyncio.CancelledError):
            await work
        await other
        with self.assertRaises(TimeoutError):
            await self.actions.invoke(Command("game", "timeout"))
        with self.assertRaises(RuntimeError):
            await self.actions.invoke(Command("game", "next"))
        self.actions.confirm("game")
        await self.actions.invoke(Command("game", "after"))

    async def test_preempt_only_cooperative_owner(self):
        running = asyncio.Event()

        async def safe():
            running.set()
            await self.release.wait()

        work = asyncio.create_task(self.actions.run("body", safe, interruptible=True))
        await running.wait()
        await self.actions.invoke(Command("body", "look"), priority=8)
        with self.assertRaises(Preempted):
            await work
