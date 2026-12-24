import asyncio
import unittest
from dataclasses import replace

from feina.contracts.agent import (
    Answer,
    BeforeStep,
    BudgetExceeded,
    Call,
    Harness,
    Loop,
    Model,
    OnStopping,
)
from feina.contracts.tools import ToolCalls
from feina.kernel import Kernel, Plugin
from feina.plugins.agent import DefaultLoopPlugin, HarnessPlugin


class HarnessTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.kernel = await self.enterAsyncContext(Kernel())
        self.requests = []
        self.calls = []
        self.responses = []
        self.entered = asyncio.Event()
        self.release = asyncio.Event()
        owner = self

        class Backend(Plugin):
            id = "backend"
            provides = (Model, ToolCalls)

            async def setup(self, ctx):
                ctx.provide(Model, self)
                ctx.provide(ToolCalls, self)

            async def decide(self, prompt):
                owner.requests.append(prompt)
                if prompt.input == "wait":
                    owner.entered.set()
                    await owner.release.wait()
                return owner.responses.pop(0) if owner.responses else Answer(prompt.input)

            async def invoke(self, name, args, *, manual):
                owner.calls.append((name, args, manual))
                if name == "timeout":
                    raise TimeoutError
                return args

        for plugin in (HarnessPlugin, DefaultLoopPlugin, Backend):
            await self.kernel.load(plugin)
        self.harness = self.kernel.require(Harness)
        self.s = self.harness.open()

    async def test_tool_feedback_and_history(self):
        self.responses.extend([Answer("", (Call(str(i), "echo", {"i": i}),)) for i in range(2)])
        self.responses.append(Answer("done"))
        self.assertEqual(await self.s.followup("go"), "done")
        self.assertEqual(self.calls, [("echo", {"i": i}, False) for i in range(2)])
        self.assertEqual(len(self.requests[-1].exchanges), 2)
        await self.s.followup("next")
        self.assertEqual(self.requests[-1].history, (("go", "done"),))
        self.assertNotIn("done", repr(self.s.log))

    async def test_inbox(self):
        self.s.inject("note")
        self.assertEqual(self.requests, [])
        first = self.s.followup("wait")
        await asyncio.wait_for(self.entered.wait(), 1)
        second = self.s.followup("later")
        self.s.steer("urgent")
        self.release.set()
        await asyncio.gather(first, second)
        self.assertEqual([r.input for r in self.requests], ["wait", "urgent", "later"])
        self.assertEqual(self.requests[0].notes, ("note",))
        self.assertEqual(await self.s.steer("wake"), "wake")

    async def test_cancel_and_isolation(self):
        first = self.s.followup("wait")
        await asyncio.wait_for(self.entered.wait(), 1)
        other = self.harness.open()
        self.assertEqual(await other.followup("independent"), "independent")
        next_turn = self.s.followup("continue")
        self.s.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await first
        self.assertEqual(await next_turn, "continue")
        self.assertFalse(self.requests[-1].history)

    async def test_failure_does_not_replay(self):
        self.responses.append(Answer("", (Call("x", "timeout", {}),)))
        with self.assertRaises(TimeoutError):
            await self.s.followup("go")
        await self.s.followup("ok")
        self.assertEqual(len(self.calls), 1)

    async def test_replace_loop_and_retire(self):
        first = self.s.followup("wait")
        pending = self.s.followup("queued")
        await asyncio.wait_for(self.entered.wait(), 1)
        await self.kernel.unload(DefaultLoopPlugin.id)
        self.assertTrue(first.cancelled() and pending.cancelled())
        with self.assertRaises(RuntimeError):
            self.s.followup("stale")
        await self.kernel.unload("backend")

        class Echo(Plugin):
            id = "echo"
            provides = (Loop,)

            async def setup(self, ctx):
                ctx.provide(Loop, self)

            async def run(self, turn):
                return turn.input.upper()

        await self.kernel.load(Echo)
        self.assertEqual(await self.kernel.require(Harness).open().followup("hello"), "HELLO")

    async def test_hooks_and_budget(self):
        class Extend(Plugin):
            id = "extend"

            async def setup(self, ctx):
                ctx.hook(BeforeStep, lambda p: replace(p, system="custom"))
                ctx.hook(OnStopping, lambda s: replace(s, continuation="again"))

        await self.kernel.load(Extend)
        with self.assertRaises(BudgetExceeded):
            await self.harness.open(max_steps=2).followup("start")
        self.assertEqual([r.system for r in self.requests], ["custom", "custom"])

    async def test_batch_limits_before_effects(self):
        call = Call("x", "echo", {})
        for options, calls, error in [
            ({"max_steps": 1}, (call,), BudgetExceeded),
            ({"max_calls": 1}, (call, Call("y", "echo", {})), BudgetExceeded),
            ({}, (call, call), ValueError),
        ]:
            self.responses.append(Answer("", calls))
            with self.assertRaises(error):
                await self.harness.open(**options).followup("go")
        self.assertFalse(self.calls)

    async def test_close_before_start(self):
        first = self.s.followup("go")
        pending = self.s.followup("later")
        await self.s.close()
        self.assertTrue(first.cancelled() and pending.cancelled())
        self.assertFalse(self.requests)

    async def test_inject_does_not_force_a_step(self):
        result = self.s.followup("wait")
        await asyncio.wait_for(self.entered.wait(), 1)
        self.s.inject("later")
        self.release.set()
        await result
        self.assertEqual(len(self.requests), 1)
        await self.s.followup("next")
        self.assertEqual(self.requests[-1].notes, ("later",))

    async def test_mid_tool_steer(self):
        self.responses.extend([Answer("checking", (Call("x", "echo", {}),)), Answer("done")])
        first = self.s.followup("wait")
        await asyncio.wait_for(self.entered.wait(), 1)
        self.s.steer("new")
        self.release.set()
        await first
        self.assertEqual(self.requests[-1].exchanges[0].after, ("new",))
