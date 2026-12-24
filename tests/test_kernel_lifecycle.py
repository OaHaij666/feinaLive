import asyncio
import unittest
from dataclasses import dataclass

from feina.kernel import Context, Kernel, Plugin, State


class Directory:
    pass


@dataclass
class Connection:
    registry: Directory


class Provider(Plugin):
    id = "tools"
    provides = (Directory,)

    async def setup(self, ctx: Context):
        ctx.provide(Directory, Directory())


class Client(Plugin):
    id = "client"
    requires = (Directory,)
    provides = (Connection,)

    async def setup(self, ctx: Context):
        ctx.provide(Connection, Connection(ctx.require(Directory)))


class LifecycleTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.kernel = Kernel()
        self.addAsyncCleanup(self.kernel.shutdown)

    async def test_disabled_registration_never_runs_setup(self):
        calls = []

        class Disabled(Client):
            async def setup(self, ctx):
                calls.append(self)
                await super().setup(ctx)

        await self.kernel.load(Disabled, enabled=False)
        await self.kernel.load(Provider)
        self.assertEqual(calls, [])
        self.assertIs(self.kernel.status("client").state, State.DISABLED)
        self.assertFalse(self.kernel.status("client").blocked)
        await self.kernel.enable("client")
        self.assertEqual(len(calls), 1)

    async def test_dependency_chain_restarts_with_new_instances(self):
        events = []

        class Tools(Provider):
            async def setup(self, ctx: Context):
                await super().setup(ctx)
                ctx.dispose(lambda: events.append(self.id))

        class Link(Client):
            async def setup(self, ctx: Context):
                await super().setup(ctx)
                ctx.dispose(lambda: events.append(self.id))

        class Listener(Plugin):
            id = "listener"
            requires = (Connection,)

            async def setup(self, ctx: Context):
                def release():
                    kernel.require(Connection)
                    events.append(self.id)

                ctx.dispose(release)

        kernel = self.kernel
        for plugin in Listener, Link, Tools:
            await kernel.load(plugin)
        old = kernel.require(Connection)
        await kernel.disable("tools")
        self.assertEqual(events, ["listener", "client", "tools"])
        self.assertIs(kernel.status("tools").state, State.DISABLED)
        self.assertIs(kernel.status("client").state, State.WAITING)
        self.assertEqual(kernel.status("listener").missing, (Connection,))
        await kernel.enable("tools")
        self.assertIs(kernel.status("listener").state, State.ACTIVE)
        new = kernel.require(Connection)
        self.assertIsNot(old, new)
        self.assertIsNot(old.registry, new.registry)
        self.assertIs(new.registry, kernel.require(Directory))

    async def test_chain_rejects_external_lookups_before_first_disposer_waits(self):
        started, finish = asyncio.Event(), asyncio.Event()
        kernel = self.kernel

        class Slow(Client):
            async def setup(self, ctx):
                await super().setup(ctx)

                async def close():
                    started.set()
                    await finish.wait()
                    self.provider = kernel.require(Directory)

                ctx.dispose(close)

        await kernel.load(Provider)
        await kernel.load(Slow)
        async with asyncio.timeout(2):
            stop = asyncio.create_task(kernel.disable("tools"))
            await started.wait()
            try:
                with self.assertRaises(LookupError):
                    kernel.require(Directory)
            finally:
                finish.set()
                await stop
            await kernel.enable("tools")
            self.assertIs(kernel.require(Connection).registry, kernel.require(Directory))

    async def test_disabled_consumer_stays_disabled_after_replacement(self):
        class Replacement(Provider):
            id = "other"

        await self.kernel.load(Provider)
        await self.kernel.load(Client)
        await self.kernel.disable("client")
        await self.kernel.unload("tools")
        with self.assertRaises(KeyError):
            self.kernel.status("tools")
        await self.kernel.load(Replacement)
        self.assertIs(self.kernel.status("client").state, State.DISABLED)
        await self.kernel.enable("client")
        self.assertIs(self.kernel.status("client").state, State.ACTIVE)

    async def test_duplicate_id_or_service_does_not_change_the_registry(self):
        class Duplicate(Provider):
            id = "other"

        await self.kernel.load(Provider)
        before = self.kernel.require(Directory)
        with self.assertRaisesRegex(ValueError, "tools"):
            await self.kernel.load(Provider)
        with self.assertRaisesRegex(ValueError, "tools.*other|other.*tools"):
            await self.kernel.load(Duplicate)
        self.assertIs(before, self.kernel.require(Directory))
        await self.kernel.disable("tools")
        with self.assertRaisesRegex(ValueError, "Directory"):
            await self.kernel.load(Duplicate)
        with self.assertRaises(KeyError):
            self.kernel.status("other")

    async def test_cycle_rejected_before_registration(self):
        class Cycle(Provider):
            requires = (Connection,)

        await self.kernel.load(Client)
        with self.assertRaisesRegex(ValueError, "client.*tools|tools.*client"):
            await self.kernel.load(Cycle)
        await self.kernel.load(Provider)
        self.assertIs(self.kernel.status("client").state, State.ACTIVE)

    async def test_failed_consumer_needs_explicit_retry(self):
        attempts = []

        class Flaky(Client):
            async def setup(self, ctx: Context):
                attempts.append(self)
                if len(attempts) == 1:
                    raise ValueError("first attempt")
                await super().setup(ctx)

        await self.kernel.load(Flaky)
        with self.assertRaises(ExceptionGroup):
            await self.kernel.load(Provider)
        self.assertIs(self.kernel.status("tools").state, State.ACTIVE)
        await self.kernel.disable("tools")
        await self.kernel.enable("tools")
        self.assertEqual(len(attempts), 1)
        await self.kernel.enable("client")
        self.assertIsNot(attempts[0], attempts[1])
        self.assertIsNone(self.kernel.status("client").error)

    async def test_parallel_requests_do_not_duplicate_activations(self):
        count = []

        class Slow(Provider):
            async def setup(self, ctx: Context):
                await asyncio.sleep(0)
                count.append("start")
                await super().setup(ctx)
                ctx.dispose(lambda: count.append("stop"))

        await self.kernel.load(Slow)
        await asyncio.gather(*(self.kernel.disable("tools") for _ in range(8)))
        await asyncio.gather(*(self.kernel.enable("tools") for _ in range(8)))
        await self.kernel.shutdown()
        self.assertEqual(count, ["start", "stop"] * 2)

    async def test_cleanup_error_is_reported_and_prevents_reactivation(self):
        closed = []

        def fail():
            raise OSError("close failed")

        class Uncertain(Provider):
            async def setup(self, ctx: Context):
                await super().setup(ctx)
                ctx.dispose(lambda: closed.append(self.id))
                ctx.dispose(fail)

        await self.kernel.load(Uncertain)
        with self.assertRaises(ExceptionGroup):
            await self.kernel.disable("tools")
        self.assertIs(self.kernel.status("tools").state, State.FAILED)
        self.assertEqual(closed, ["tools"])
        with self.assertRaises(LookupError):
            self.kernel.require(Directory)
        for operation in self.kernel.enable, self.kernel.unload:
            with self.assertRaises(RuntimeError):
                await operation("tools")

    async def test_cancellation_during_rollback_cannot_leave_a_cleanup_unfinished(self):
        entered, release, completed = asyncio.Event(), asyncio.Event(), asyncio.Event()

        async def close():
            entered.set()
            await release.wait()
            completed.set()

        class Broken(Provider):
            async def setup(self, ctx: Context):
                ctx.dispose(close)
                raise ValueError("startup failed")

        async with asyncio.timeout(2):
            operation = asyncio.create_task(self.kernel.load(Broken))
            await entered.wait()
            operation.cancel()
            await asyncio.sleep(0)
            release.set()
            with self.assertRaises(asyncio.CancelledError):
                await operation
        self.assertTrue(completed.is_set())
        self.assertIs(self.kernel.status("tools").state, State.FAILED)

    async def test_repeated_cancellation_does_not_interrupt_teardown(self):
        entered, release, completed = asyncio.Event(), asyncio.Event(), asyncio.Event()

        async def close():
            entered.set()
            await release.wait()
            completed.set()

        class SlowExit(Provider):
            async def setup(self, ctx: Context):
                await super().setup(ctx)
                ctx.dispose(close)

        async with asyncio.timeout(2):
            await self.kernel.load(SlowExit)
            operation = asyncio.create_task(self.kernel.disable("tools"))
            await entered.wait()
            with self.assertRaises(LookupError):
                self.kernel.require(Directory)
            for _ in range(2):
                operation.cancel()
                await asyncio.sleep(0)
            release.set()
            with self.assertRaises(asyncio.CancelledError):
                await operation
        self.assertTrue(completed.is_set())
        self.assertIs(self.kernel.status("tools").state, State.DISABLED)

    async def test_worker_exception_during_exit_blocks_unsafe_restart(self):
        running = asyncio.Event()
        callbacks = []

        async def worker():
            running.set()
            try:
                await asyncio.Event().wait()
            finally:
                raise OSError("transport cleanup failed")

        class Worker(Provider):
            async def setup(self, ctx: Context):
                await super().setup(ctx)
                ctx.dispose(lambda: callbacks.append("disposed"))
                ctx.task(worker())
                await running.wait()

        await self.kernel.load(Worker)
        with self.assertLogs("feina.kernel", level="ERROR"), self.assertRaises(ExceptionGroup):
            await self.kernel.disable("tools")
        self.assertEqual(callbacks, ["disposed"])
        self.assertIs(self.kernel.status("tools").state, State.FAILED)
        with self.assertRaises(RuntimeError):
            await self.kernel.enable("tools")
