import asyncio
import unittest
from time import monotonic
from unittest.mock import patch

from feina.contracts.activity import Activities, Activity, Mode, Next, Notice, State
from feina.kernel import Kernel, Plugin
from feina.plugins.activities import ActivityPlugin


async def until(predicate):
    async with asyncio.timeout(2):
        while not predicate():
            await asyncio.sleep(0.002)


class Lifecycle(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.k = await self.enterAsyncContext(Kernel())
        await self.k.load(ActivityPlugin)
        self.a = self.k.require(Activities)
        self.events = []
        log = self.events

        class Program:
            async def step(self, mail):
                log.append([m.text for m in mail])
                return Next.wait()

            async def close(self):
                log.append("closed")

        class Example(Plugin):
            id = "example"
            requires = (Activities,)

            async def setup(self, ctx):
                for name in ("one", "two"):
                    ctx.dispose(ctx.require(Activities).register(Activity(name, Program)))

        await self.k.load(Example)

    async def test_non_agent_routing_and_switch(self):
        await self.a.start("one")
        await until(lambda: self.events)
        await self.a.switch("one", "two")
        await until(lambda: len(self.events) == 2)
        self.assertEqual(self.a.view("one").state, State.PAUSED)
        self.a.send("one", Notice("old", key="s"))
        self.a.send("one", Notice("new", key="s"))
        now = monotonic()
        with patch("feina.contracts.activity.monotonic", return_value=now) as clock:
            self.assertTrue(self.a.send("one", Notice("expired", created=now, ttl=1)))
            self.a.send("one", Notice("ignore", mode=Mode.SILENT))
            self.assertEqual(self.a.view("one").pending, 2)
            clock.return_value = now + 1
            self.assertEqual(self.a.view("one").pending, 1)
            await self.a.resume("one")
            await until(lambda: len(self.events) == 3)
            self.assertEqual(self.events[-1], ["new"])
            self.assertEqual(self.a.view("one").dropped, 1)
        self.a.send("one", Notice("note", mode=Mode.PASSIVE))
        await asyncio.sleep(0.01)
        self.assertEqual(len(self.events), 3)
        self.a.send("one", Notice("wake"))
        await until(lambda: len(self.events) == 4)
        self.assertEqual(self.events[-1], ["note", "wake"])
        await self.k.disable("example")
        self.assertEqual(self.events.count("closed"), 2)
        self.assertFalse(self.a.send("one", Notice("late")))
        await self.k.enable("example")
        self.assertEqual(self.a.view("one").state, State.STOPPED)

    async def test_timer_and_finalization(self):
        seen = []

        class Counter:
            async def step(self, mail):
                seen.append(1)
                return Next.after(0.005) if len(seen) < 3 else Next.finish()

            async def close(self):
                seen.append("closed")

        self.a.register(Activity("counter", Counter))
        await self.a.start("counter")
        await until(lambda: self.a.view("counter").state == State.FINISHED)
        self.assertEqual(seen, [1, 1, 1, "closed"])
        await self.a.stop("counter")
        self.assertEqual(seen.count("closed"), 1)

    async def test_bad_replacement_does_not_stop_old_program(self):
        def fail():
            raise ValueError("factory failed")

        self.a.register(Activity("bad", fail))
        await self.a.start("one")
        with self.assertRaises(ValueError):
            await self.a.switch("one", "bad")
        self.assertEqual(self.a.view("one").state, State.RUNNING)
        await self.k.disable("activities")
        with self.assertRaises(RuntimeError):
            await self.a.start("one")
