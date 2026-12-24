"""Contracts exercised through public Context and Kernel methods only."""

import asyncio
import gc
import unittest
import weakref
from dataclasses import FrozenInstanceError, dataclass

from feina.kernel import Context, Guard, HookUnavailable, Kernel, Plugin, Transform


@dataclass(frozen=True, slots=True)
class Posted:
    text: str


@dataclass(frozen=True, slots=True)
class OtherPost(Posted):
    pass


BeforeSend = Transform(str)
MaySend = Guard(str)


class Publisher(Plugin):
    id = "publisher"
    provides = (Context,)

    async def setup(self, ctx):
        # Test-only access to a sender. Production plugins publish narrow services.
        ctx.provide(Context, ctx)


class DispatchTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.kernel = await self.enterAsyncContext(Kernel())
        await self.kernel.load(Publisher)
        self.sender = self.kernel.require(Context)

    async def test_events_fan_out_and_wait_without_exposing_failures(self):
        first, second, release = asyncio.Event(), asyncio.Event(), asyncio.Event()
        delivered = []

        async def slow(event):
            first.set()
            await second.wait()
            await release.wait()
            delivered.append(event)

        async def fast(event):
            await first.wait()
            second.set()
            delivered.append(event)

        def broken(event):
            raise ValueError("private error " + event.text)

        self.sender.on(Posted, slow)
        self.sender.on(Posted, broken)
        self.sender.on(Posted, fast)
        post = Posted("private payload")
        async with asyncio.timeout(2):
            with self.assertLogs("feina.kernel", level="ERROR") as log:
                sending = asyncio.create_task(self.sender.emit(post))
                await second.wait()
                self.assertFalse(sending.done())
                release.set()
                self.assertIsNone(await sending)
        self.assertEqual(delivered, [post, post])
        self.assertEqual(len(log.output), 1)
        self.assertIn("publisher", log.output[0])
        self.assertIn("ValueError", log.output[0])
        self.assertNotIn("private", log.output[0])

    async def test_events_use_exact_frozen_types_and_private_registries(self):
        received = []
        self.sender.on(Posted, received.append)
        with self.assertRaises(TypeError):
            self.sender.on(dict, received.append)
        with self.assertRaises(TypeError):
            await self.sender.emit({})
        with self.assertRaises(TypeError):
            await self.sender.emit(Posted)
        await self.sender.emit(OtherPost("child"))
        async with Kernel() as other:
            await other.load(Publisher)
            await other.require(Context).emit(Posted("elsewhere"))
        self.assertFalse(received)
        await self.sender.emit(Posted("here"))
        self.assertEqual(received, [Posted("here")])

    async def test_snapshot_and_removal_are_per_registration(self):
        received = []

        def add_next(event):
            remove()
            self.sender.on(Posted, received.append)

        remove = self.sender.on(Posted, add_next)
        with self.assertRaises(ValueError):
            self.sender.on(Posted, add_next)
        await self.sender.emit(Posted("first"))
        remove()
        await self.sender.emit(Posted("second"))
        self.assertEqual(received, [Posted("second")])
        self.assertEqual(len(self.kernel.listeners(Posted)), 1)

    async def test_listener_cancellation_is_local_but_caller_cancellation_propagates(self):
        started, finished = asyncio.Event(), asyncio.Event()
        received = []

        async def cancelled(event):
            raise asyncio.CancelledError

        async def slow(event):
            try:
                started.set()
                await asyncio.Event().wait()
            finally:
                finished.set()

        self.sender.on(Posted, cancelled)
        self.sender.on(Posted, received.append)
        await self.sender.emit(Posted("one"))
        self.assertEqual(received, [Posted("one")])
        self.sender.on(Posted, slow)
        async with asyncio.timeout(2):
            task = asyncio.create_task(self.sender.emit(Posted("two")))
            await started.wait()
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
        self.assertTrue(finished.is_set())

    async def test_priorities_ties_distinct_keys_and_immutable_diagnostics(self):
        also_text = Transform(str)

        async def prefix(text):
            await asyncio.sleep(0)
            return "[" + text

        def suffix(text):
            return text + "]"

        self.assertEqual(await self.sender.apply(BeforeSend, "a"), "a")
        self.sender.hook(BeforeSend, str.upper, priority=-1)
        self.sender.hook(BeforeSend, prefix, priority=10)
        self.sender.hook(BeforeSend, suffix, priority=10)
        self.assertEqual(await self.sender.apply(BeforeSend, "abc"), "[ABC]")
        self.assertEqual(await self.sender.apply(also_text, "abc"), "abc")
        view = self.kernel.hooks(BeforeSend)
        self.assertEqual([item.priority for item in view], [10, 10, -1])
        self.assertEqual([item.handler for item in view], ["prefix", "suffix", "upper"])
        self.assertTrue(all(item.plugin_id == "publisher" for item in view))
        with self.assertRaises(FrozenInstanceError):
            view[0].priority = 0
        await self.kernel.disable("publisher")
        self.assertEqual(self.kernel.hooks(BeforeSend), ())
        self.assertEqual(len(view), 3)

    async def test_guard_requires_explicit_boolean_and_short_circuits(self):
        trail = []

        async def gate(text):
            trail.append(text)
            return text != "deny"

        self.assertIs(await self.sender.check(MaySend, "open"), True)
        self.sender.hook(MaySend, gate, priority=20)
        self.sender.hook(MaySend, lambda text: 1)
        self.assertIs(await self.sender.check(MaySend, "deny"), False)
        with self.assertRaises(TypeError):
            await self.sender.check(MaySend, "bad return")
        self.assertEqual(trail, ["deny", "bad return"])

    async def test_transform_passes_each_value_in_order_and_rejects_wrong_types(self):
        trail = []

        async def twice(text):
            trail.append(text)
            return text * 2

        self.sender.hook(BeforeSend, twice)
        self.sender.hook(BeforeSend, lambda text: text + "!", priority=1)
        self.assertEqual(await self.sender.apply(BeforeSend, "x"), "x!x!")
        self.assertEqual(trail, ["x!"])
        self.sender.hook(BeforeSend, lambda text: None, priority=2)
        for operation in (
            self.sender.apply(BeforeSend, "bad output"),
            self.sender.apply(BeforeSend, 42),
            self.sender.check(MaySend, None),
            self.sender.check(BeforeSend, "wrong kind"),
            self.sender.apply(MaySend, "wrong kind"),
        ):
            with self.assertRaises(TypeError):
                await operation
        self.assertEqual(trail, ["x!"])

    async def test_hook_failure_stops_chain_and_keeps_original_exception(self):
        def broken(text):
            raise OSError("policy unavailable")

        for key, invoke in ((BeforeSend, self.sender.apply), (MaySend, self.sender.check)):
            self.sender.hook(key, broken, priority=100)
            self.sender.hook(key, self.fail)
            with self.assertRaisesRegex(OSError, "policy unavailable"):
                await invoke(key, "should not reach the next handler")
        with self.assertRaises(TypeError):
            self.sender.hook(Posted, broken)
        with self.assertRaises(TypeError):
            self.sender.hook(MaySend, broken, priority=1.5)


class DispatchLifetime(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.kernel = await self.enterAsyncContext(Kernel())
        await self.kernel.load(Publisher)
        self.sender = self.kernel.require(Context)

    async def test_setup_is_atomic_even_when_rollback_is_required(self):
        staged, finish = asyncio.Event(), asyncio.Event()
        received = []

        class Pending(Plugin):
            id = "pending"
            provides = (str,)

            async def setup(self, ctx):
                ctx.on(Posted, received.append)
                ctx.hook(BeforeSend, str.upper)
                ctx.hook(MaySend, lambda text: False)
                staged.set()
                await finish.wait()
                # Missing export will fail commit even though setup returns.

        async with asyncio.timeout(2):
            load = asyncio.create_task(self.kernel.load(Pending))
            await staged.wait()
            await self.sender.emit(Posted("early"))
            self.assertEqual(self.kernel.hooks(BeforeSend), ())
            self.assertIs(await self.sender.check(MaySend, "early"), True)
            finish.set()
            with self.assertRaises(ExceptionGroup):
                await load
        self.assertEqual(self.kernel.listeners(Posted), ())
        self.assertEqual(self.kernel.hooks(MaySend), ())
        self.assertEqual(await self.sender.apply(BeforeSend, "after"), "after")
        self.assertFalse(received)

    async def test_cancel_only_exiting_listener_wait_before_dispose(self):
        started, cleaning, release, other = (asyncio.Event() for _ in range(4))
        trail = []

        class Listener(Plugin):
            id = "listener"

            async def setup(self, ctx):
                ctx.on(Posted, self.listen)
                ctx.dispose(lambda: trail.append("disposed"))

            async def listen(self, event):
                started.set()
                try:
                    await asyncio.Event().wait()
                finally:
                    cleaning.set()
                    await release.wait()
                    trail.append("finished")

        async def neighbor(event):
            await other.wait()
            trail.append(event.text)

        await self.kernel.load(Listener)
        self.sender.on(Posted, neighbor)
        self.assertEqual(
            [d.plugin_id for d in self.kernel.listeners(Posted)], ["listener", "publisher"]
        )
        async with asyncio.timeout(2):
            send = asyncio.create_task(self.sender.emit(Posted("original")))
            await started.wait()
            stop = asyncio.create_task(self.kernel.unload("listener"))
            await cleaning.wait()
            self.assertFalse(stop.done())
            self.assertEqual([d.plugin_id for d in self.kernel.listeners(Posted)], ["publisher"])
            release.set()
            await stop
            self.assertFalse(send.done())
            other.set()
            await send
            await self.sender.emit(Posted("next"))
        self.assertEqual(trail, ["finished", "disposed", "original", "next"])

    async def test_hook_removed_before_its_turn_aborts_old_operation(self):
        started, release = asyncio.Event(), asyncio.Event()

        async def delay(text):
            started.set()
            await release.wait()
            return True

        class Block(Plugin):
            id = "policy"

            async def setup(self, ctx):
                ctx.hook(MaySend, lambda text: False)

        self.sender.hook(MaySend, delay, priority=5)
        await self.kernel.load(Block)
        async with asyncio.timeout(2):
            check = asyncio.create_task(self.sender.check(MaySend, "old"))
            await started.wait()
            await self.kernel.disable("policy")
            await self.kernel.enable("policy")
            release.set()
            with self.assertRaises(HookUnavailable):
                await check
        self.assertFalse(await self.sender.check(MaySend, "new"))
        self.assertEqual([d.plugin_id for d in self.kernel.hooks(MaySend)], ["publisher", "policy"])

    async def test_running_transform_is_cancelled_and_cannot_return_a_stale_value(self):
        entered, finished = asyncio.Event(), asyncio.Event()

        async def transform(text):
            entered.set()
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                finished.set()
                return "obsolete"

        class Extension(Plugin):
            id = "extension"

            async def setup(self, ctx):
                ctx.hook(BeforeSend, transform)

        await self.kernel.load(Extension)
        async with asyncio.timeout(2):
            apply = asyncio.create_task(self.sender.apply(BeforeSend, "start"))
            await entered.wait()
            await self.kernel.disable("extension")
            with self.assertRaises(HookUnavailable):
                await apply
        self.assertTrue(finished.is_set())
        self.assertEqual(await self.sender.apply(BeforeSend, "next"), "next")

    async def test_sender_shutdown_cancels_invocations_and_invalidates_context(self):
        entered, cancelled = asyncio.Event(), asyncio.Event()

        async def policy(text):
            entered.set()
            try:
                await asyncio.Event().wait()
            finally:
                cancelled.set()

        class Extension(Plugin):
            id = "extension"

            async def setup(self, ctx):
                ctx.hook(MaySend, policy)

        await self.kernel.load(Extension)
        async with asyncio.timeout(2):
            call = asyncio.create_task(self.sender.check(MaySend, "old"))
            await entered.wait()
            await self.kernel.disable("publisher")
            with self.assertRaises(HookUnavailable):
                await call
        self.assertTrue(cancelled.is_set())
        with self.assertRaises(RuntimeError):
            await self.sender.emit(Posted("late"))
        with self.assertRaises(RuntimeError):
            self.sender.hook(MaySend, policy)

    async def test_repeated_restart_no_duplicates_and_old_disposer_is_harmless(self):
        observed, disposers = [], []

        class Extension(Plugin):
            id = "extension"
            requires = (Context,)

            async def setup(self, ctx):
                disposers.append(ctx.on(Posted, observed.append))
                ctx.hook(BeforeSend, str.upper)

        await self.kernel.load(Extension)
        for i in range(3):
            await self.kernel.disable("publisher")
            self.assertEqual(self.kernel.listeners(Posted), ())
            self.assertEqual(self.kernel.hooks(BeforeSend), ())
            await self.kernel.enable("publisher")
            disposers[0]()
            await self.kernel.require(Context).emit(Posted(str(i)))
            self.assertEqual(len(self.kernel.hooks(BeforeSend)), 1)
        self.assertEqual(observed, [Posted("0"), Posted("1"), Posted("2")])

    async def test_parent_cancellation_cannot_be_turned_into_permission(self):
        entered = asyncio.Event()

        async def suppress_cancel(text):
            try:
                entered.set()
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                return True

        self.sender.hook(MaySend, suppress_cancel)
        async with asyncio.timeout(2):
            decision = asyncio.create_task(self.sender.check(MaySend, "cancel"))
            await entered.wait()
            decision.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await decision

    async def test_hook_cannot_commit_if_an_earlier_registration_has_retired(self):
        remove = self.sender.hook(BeforeSend, str.lower, priority=3)

        def retire_previous(text):
            remove()
            return text

        self.sender.hook(BeforeSend, retire_previous)
        with self.assertRaises(HookUnavailable):
            await self.sender.apply(BeforeSend, "OLD")
        self.assertEqual(await self.sender.apply(BeforeSend, "NEW"), "NEW")

    async def test_dispatch_is_unavailable_during_setup_and_old_handlers_never_escape(self):
        trace = []

        class Broken(Plugin):
            id = "broken"

            async def setup(self, ctx):
                ctx.on(Posted, trace.append)
                await ctx.emit(Posted("internal"))

        with self.assertRaises(ExceptionGroup) as problem:
            await self.kernel.load(Broken)
        self.assertIsInstance(problem.exception.exceptions[0], RuntimeError)
        await self.sender.emit(Posted("later"))
        self.assertEqual(trace, [])
        self.assertEqual(self.kernel.listeners(Posted), ())

    async def test_old_unsubscribe_and_diagnostics_do_not_retain_plugin_instances(self):
        handles, owners = [], []

        class Watcher(Plugin):
            id = "watcher"

            async def setup(self, ctx):
                owners.append(weakref.ref(self))
                handles.append(ctx.on(Posted, self.observe))
                handles.append(ctx.hook(MaySend, self.allow))

            def observe(self, event):
                pass

            def allow(self, text):
                return True

        await self.kernel.load(Watcher)
        snapshot = self.kernel.listeners(Posted) + self.kernel.hooks(MaySend)
        await self.kernel.unload("watcher")
        gc.collect()
        self.assertIsNone(owners[0]())
        self.assertEqual([item.handler for item in snapshot], ["observe", "allow"])
        for remove in handles:
            remove()

    async def test_nested_emit_can_finish_while_an_unrelated_plugin_stops(self):
        entered, release = asyncio.Event(), asyncio.Event()
        received = []

        async def nested(event):
            entered.set()
            await release.wait()
            await self.sender.emit(OtherPost(event.text.upper()))

        class Idle(Plugin):
            id = "idle"

            async def setup(self, ctx):
                ctx.hook(MaySend, lambda text: False)

        self.sender.on(Posted, nested)
        self.sender.on(OtherPost, received.append)
        await self.kernel.load(Idle)
        async with asyncio.timeout(2):
            call = asyncio.create_task(self.sender.emit(Posted("example")))
            await entered.wait()
            await self.kernel.disable("idle")
            release.set()
            await call
        self.assertEqual(received, [OtherPost("EXAMPLE")])

    async def test_callbacks_cannot_await_their_own_lifecycle(self):
        errors = []

        async def observe(event):
            try:
                await self.kernel.disable("publisher")
            except RuntimeError as error:
                errors.append(str(error))

        async def guard(text):
            await self.kernel.shutdown()
            return True

        self.sender.on(Posted, observe)
        self.sender.hook(MaySend, guard)
        await self.sender.emit(Posted("stop"))
        self.assertEqual(len(errors), 1)
        with self.assertRaisesRegex(RuntimeError, "lifecycle"):
            await self.sender.check(MaySend, "stop")
        await self.kernel.disable("publisher")
        self.assertEqual(self.kernel.listeners(Posted), ())

    async def test_callback_scope_is_kernel_local_and_covers_setup_and_cleanup(self):
        outer = self.kernel
        blocked = []

        class Managed(Plugin):
            id = "managed"

            async def setup(self, ctx):
                async def attempt():
                    try:
                        await outer.enable("publisher")
                    except RuntimeError:
                        blocked.append(self.id)

                await attempt()
                ctx.dispose(attempt)

        async def manage_another_kernel(event):
            async with Kernel() as other:
                await other.load(Publisher)
                blocked.append("other kernel ok")

        self.sender.on(Posted, manage_another_kernel)
        await self.kernel.load(Managed)
        await self.sender.emit(Posted("go"))
        await self.kernel.unload("managed")
        self.assertEqual(blocked, ["managed", "other kernel ok", "managed"])

    async def test_background_work_started_after_setup_also_obeys_lifecycle_boundary(self):
        async def work():
            with self.assertRaisesRegex(RuntimeError, "lifecycle"):
                await self.kernel.disable("publisher")
            return "done"

        self.assertEqual(await self.sender.task(work()), "done")
        await self.kernel.disable("publisher")
