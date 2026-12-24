import asyncio
import unittest
from dataclasses import dataclass

from feina.kernel import Context, Kernel, Plugin, State


class Clock:
    pass


@dataclass
class Display:
    clock: Clock
    context: Context


class ClockPlugin(Plugin):
    id = "clock"
    provides = (Clock,)

    async def setup(self, ctx: Context):
        ctx.provide(Clock, Clock())


class DisplayPlugin(Plugin):
    id = "display"
    requires = (Clock,)
    provides = (Display,)

    async def setup(self, ctx: Context):
        ctx.provide(Display, Display(ctx.require(Clock), ctx))


class KernelTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.kernel = Kernel()
        self.addAsyncCleanup(self.kernel.shutdown)

    async def test_consumer_can_arrive_first(self):
        await self.kernel.load(DisplayPlugin)
        before = self.kernel.status("display")
        self.assertIs(before.state, State.WAITING)
        self.assertEqual(before.missing, (Clock,))
        with self.assertRaises(LookupError):
            self.kernel.require(Display)
        await self.kernel.load(ClockPlugin)
        self.assertIs(self.kernel.status("display").state, State.ACTIVE)
        self.assertIs(self.kernel.require(Display).clock, self.kernel.require(Clock))
        self.assertIs(before.state, State.WAITING)

    async def test_no_global_services_or_access_to_undeclared_dependencies(self):
        async with Kernel() as other:
            await self.kernel.load(ClockPlugin)
            await other.load(ClockPlugin)
            self.assertIsNot(self.kernel.require(Clock), other.require(Clock))
            await self.kernel.load(DisplayPlugin)
            ctx = self.kernel.require(Display).context
            with self.assertRaises(LookupError):
                ctx.require(Display)
            with self.assertRaises(RuntimeError):
                ctx.provide(Display, Display(Clock(), ctx))
            await self.kernel.shutdown()
            with self.assertRaises(RuntimeError):
                ctx.require(Clock)
            with self.assertRaises(RuntimeError):
                ctx.dispose(lambda: None)
            self.assertIsInstance(other.require(Clock), Clock)

    async def test_publish_all_services_only_after_setup_finishes(self):
        staged, release = asyncio.Event(), asyncio.Event()

        class Pair(Plugin):
            id = "pair"
            provides = (Clock, Display)

            async def setup(self, ctx):
                ctx.provide(Clock, Clock())
                staged.set()
                await release.wait()
                ctx.provide(Display, Display(Clock(), ctx))

        async with asyncio.timeout(2):
            task = asyncio.create_task(self.kernel.load(Pair))
            await staged.wait()
            self.assertIs(self.kernel.status("pair").state, State.STARTING)
            with self.assertRaises(LookupError):
                self.kernel.require(Clock)
            release.set()
            await task
        self.assertIsInstance(self.kernel.require(Clock), Clock)
        self.assertIsInstance(self.kernel.require(Display), Display)

    async def test_setup_failure_rolls_back_tasks_and_disposers_once(self):
        events = []
        started = asyncio.Event()

        async def worker():
            try:
                started.set()
                await asyncio.Event().wait()
            finally:
                events.append("task")

        async def cleanup():
            await asyncio.sleep(0)
            events.append("second")

        class Broken(ClockPlugin):
            async def setup(self, ctx):
                await super().setup(ctx)
                ctx.dispose(lambda: events.append("first"))
                ctx.dispose(cleanup)
                ctx.task(worker())
                await started.wait()
                raise OSError("do not expose this in status")

        await self.kernel.load(DisplayPlugin)
        with self.assertRaises(ExceptionGroup) as failure:
            await self.kernel.load(Broken)
        self.assertIsInstance(failure.exception.exceptions[0], OSError)
        snapshot = self.kernel.status("clock")
        self.assertIs(snapshot.state, State.FAILED)
        self.assertEqual(snapshot.error, "OSError")
        self.assertIs(self.kernel.status("display").state, State.WAITING)
        with self.assertRaises(LookupError):
            self.kernel.require(Clock)
        await self.kernel.shutdown()
        self.assertEqual(events, ["task", "second", "first"])

    async def test_bad_service_declarations_never_publish(self):
        class Missing(ClockPlugin):
            async def setup(self, ctx):
                pass

        class Unexpected(ClockPlugin):
            async def setup(self, ctx):
                ctx.provide(Display, Display(Clock(), ctx))

        class Duplicate(ClockPlugin):
            async def setup(self, ctx):
                await super().setup(ctx)
                await super().setup(ctx)

        for plugin in Missing, Unexpected, Duplicate:
            with self.subTest(plugin=plugin), self.assertRaises(ExceptionGroup):
                await self.kernel.load(plugin)
            with self.assertRaises(LookupError):
                self.kernel.require(Clock)
            await self.kernel.unload(plugin.id)

    async def test_cancellation_rolls_back_an_incomplete_start(self):
        started, closed = asyncio.Event(), asyncio.Event()

        class Hanging(ClockPlugin):
            async def setup(self, ctx):
                await super().setup(ctx)
                ctx.dispose(closed.set)
                started.set()
                await asyncio.Event().wait()

        async with asyncio.timeout(2):
            load = asyncio.create_task(self.kernel.load(Hanging))
            await started.wait()
            load.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await load
        self.assertTrue(closed.is_set())
        self.assertIs(self.kernel.status("clock").state, State.FAILED)
        with self.assertRaises(LookupError):
            self.kernel.require(Clock)

    async def test_shutdown_is_final_and_idempotent(self):
        await self.kernel.load(ClockPlugin)
        await self.kernel.shutdown()
        await self.kernel.shutdown()
        with self.assertRaises(RuntimeError):
            await self.kernel.load(DisplayPlugin)
        with self.assertRaises(LookupError):
            self.kernel.require(Clock)
