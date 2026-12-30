import asyncio
import unittest
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from feina.avatar import Appearance, Performance
from feina.avatar.drivers import Driver, Drivers
from feina.avatar.stage import RetirementFailed, Stage
from feina.config import Record, Store
from feina.config.catalog import Options, Preset, RouteSettings, RuntimeSettings
from feina.kernel import Guard, HookUnavailable, Kernel, Plugin, State
from feina.live import Room, Session
from feina.live.platforms import Platform, Platforms
from feina.playout import Playback
from feina.studio.library import Library
from feina.studio.screens import Screens
from feina.studio.settings import ApplyFailed, Settings
from feina.studio.video import GameVideo, VideoSource
from feina.text import TextRoute


class PluginBoundaries(unittest.IsolatedAsyncioTestCase):
    async def test_timed_out_cleanup_reserves_dependencies_until_late_completion(self):
        entered, release, completed = asyncio.Event(), asyncio.Event(), asyncio.Event()

        class Dependency:
            pass

        class Provided:
            pass

        class Provider(Plugin):
            id = "provider"
            provides = (Dependency,)

            async def setup(self, ctx):
                ctx.provide(Dependency, Dependency())

        class Slow(Plugin):
            id = "slow"
            requires = (Dependency,)
            provides = (Provided,)

            async def setup(self, ctx):
                dependency = ctx.require(Dependency)
                ctx.provide(Provided, Provided())

                async def dispose():
                    entered.set()
                    await release.wait()
                    self.assert_dependency(dependency)
                    completed.set()

                ctx.dispose(dispose)

            def assert_dependency(self, dependency):
                assert kernel.require(Dependency) is dependency

        class Unrelated(Plugin):
            id = "unrelated"

            async def setup(self, ctx):
                pass

        async with Kernel(cleanup_timeout=0.1) as kernel:
            await kernel.load(Provider)
            await kernel.load(Slow)
            try:
                with self.assertRaises(ExceptionGroup) as raised:
                    await kernel.disable("slow")
                self.assertIsInstance(raised.exception.exceptions[0], TimeoutError)
                self.assertTrue(entered.is_set())
                self.assertTrue(kernel.status("slow").blocked)
                self.assertIs(kernel.status("slow").state, State.STOPPING)
                self.assertEqual(kernel.status("slow").error, "CleanupTimeout")
                with self.assertRaises(LookupError):
                    kernel.require(Provided)
                with self.assertRaises(RuntimeError):
                    await kernel.enable("slow")
                with self.assertRaises(ExceptionGroup):
                    await kernel.disable("provider")
                self.assertIs(kernel.status("provider").state, State.ACTIVE)
                await kernel.load(Unrelated)
                await kernel.disable("unrelated")
            finally:
                release.set()
            await asyncio.wait_for(completed.wait(), 2)
            await kernel.enable("slow")
            self.assertIs(kernel.status("slow").state, State.ACTIVE)

    async def test_idle_renderer_released_when_driver_is_removed(self):
        closed = []

        class Renderer:
            def render(self, pose):
                return {}

            def close(self):
                closed.append(True)

        stage = Stage(lambda: Appearance(driver="fixture", fps=30), Performance(), Drivers())
        remove = stage.register_driver(Driver("fixture", "Fixture", "fixture.js", Renderer))
        run = asyncio.create_task(stage.run())
        try:
            with stage.subscribe() as frames:
                async with asyncio.timeout(3):
                    while (await frames.get()).module != "fixture.js":
                        pass
            await remove()
            self.assertEqual(closed, [True])
            self.assertIsNone(stage.renderer)
        finally:
            run.cancel()
            await asyncio.gather(run, return_exceptions=True)
            await stage.close()
        self.assertEqual(closed, [True])

    async def test_game_video_sources_and_stale_publishers(self):
        video = GameVideo()
        remove = video.register(VideoSource("desktop", "Desktop", True))
        video.register(VideoSource("external", "External"))
        frame = b"\xff\xd8fixture\xff\xd9"
        self.assertEqual(video.capture_sources(), {"desktop": "Desktop"})
        with self.assertRaises(KeyError):
            video.publish("external", browser=True)
        with video.subscribe("desktop") as primary, video.subscribe("external") as other:
            with video.publish("desktop", browser=True) as (send, stopped):
                send(frame)
                self.assertEqual(primary.get_nowait(), frame)
                self.assertEqual(other.get_nowait(), {"status": "waiting"})
                remove()
                self.assertIsNone(primary.get_nowait())
                self.assertTrue(stopped.is_set())
                video.register(VideoSource("desktop", "Replacement", True))
                remove()
                with self.assertRaises(ValueError):
                    send(frame)
                self.assertIn("desktop", video.describe())
        video.close()

    def test_old_browser_unbind_leaves_new_binding_intact(self):
        calls = []
        audio = Playback(lambda *_: None, lambda *_: None)
        handler = calls.append
        old = audio.bind_terminal(handler)
        with self.assertRaises(RuntimeError):
            audio.bind_terminal(handler)
        old()
        newer = audio.bind_terminal(handler)
        old()
        audio.on_terminal("played")
        newer()
        self.assertEqual(calls, ["played"])
        self.assertIsNone(audio.on_terminal)

        screens = Screens()

        def result(*args):
            calls.append(args)

        old = screens.bind_tools(result, calls.clear)
        old()
        newer = screens.bind_tools(result, calls.clear)
        old()
        screens.on_result("tool", "done", None)
        newer()
        self.assertEqual(calls[-1], ("tool", "done", None))

    def test_tracks_recover_failed_writes_and_delete_after_active_reader(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            library = Library(root)
            key = library.add("old.wav", b"old", "audio/wav")
            with patch.object(Path, "replace", side_effect=OSError("test")):
                with self.assertRaises(ValueError):
                    library.add("new.wav", b"new", "audio/wav")
                with self.assertRaises(ValueError):
                    library.delete(key)
            self.assertEqual(library.list(), Library(root).list())
            self.assertEqual({p.name for p in root.iterdir()}, {key, "index.json"})
            with library.asset(key) as (path, mime):
                library.delete(key)
                self.assertEqual(library.list(), [])
                self.assertEqual(mime, "audio/wav")
                self.assertEqual(path.read_bytes(), b"old")
                with self.assertRaises(KeyError), library.asset(key):
                    self.fail("deleted track still admits readers")
            self.assertFalse(path.exists())
            self.assertEqual(Library(root).list(), [])
            residual = root / ("a" * 32)
            residual.write_bytes(b"orphan")
            Library(root)
            self.assertFalse(residual.exists())

    async def test_retiring_dependency_rejects_new_events_and_guards(self):
        gate = Guard(int)
        entered, release = asyncio.Event(), asyncio.Event()
        disposing, disposed = asyncio.Event(), asyncio.Event()
        observed = []
        saved = []

        @dataclass(frozen=True)
        class Posted:
            value: int

        class Service:
            pass

        class Provider(Plugin):
            id = "provider"
            provides = (Service,)

            async def setup(self, ctx):
                ctx.provide(Service, Service())
                ctx.on(Posted, observed.append)
                ctx.hook(gate, lambda value: observed.append(value) or True)

                async def close():
                    disposing.set()
                    await disposed.wait()

                ctx.dispose(close)

        class Consumer(Plugin):
            id = "consumer"
            requires = (Service,)

            async def setup(self, ctx):
                async def close():
                    entered.set()
                    await release.wait()

                ctx.dispose(close)

        class Caller(Plugin):
            id = "caller"

            async def setup(self, ctx):
                saved.append(ctx)

        async with Kernel(cleanup_timeout=0.02) as kernel:
            for plugin in Provider, Consumer, Caller:
                await kernel.load(plugin)
            try:
                with self.assertRaises(ExceptionGroup):
                    await kernel.disable("provider")
                self.assertTrue(entered.is_set())
                with self.assertRaises(LookupError):
                    kernel.require(Service)
                with self.assertRaises(HookUnavailable):
                    await saved[0].check(gate, 1)
                await saved[0].emit(Posted(1))
                self.assertEqual(observed, [])
                release.set()
                await asyncio.wait_for(disposing.wait(), 1)
                with self.assertRaises(HookUnavailable):
                    await saved[0].check(gate, 2)
            finally:
                release.set()
                disposed.set()

    async def test_stubborn_startup_times_out_without_publishing_or_blocking_unrelated(self):
        booted, cancelled, released, permit = (asyncio.Event() for _ in range(4))

        class Service:
            pass

        class Slow(Plugin):
            id = "slow"
            provides = (Service,)

            async def setup(self, ctx):
                ctx.provide(Service, Service())
                ctx.dispose(released.set)
                booted.set()
                try:
                    await asyncio.Future()
                except asyncio.CancelledError:
                    cancelled.set()
                    await permit.wait()

        class Independent(Plugin):
            id = "independent"

            async def setup(self, ctx):
                pass

        async with Kernel(startup_timeout=0.15) as kernel:
            task = asyncio.create_task(kernel.load(Slow))
            await booted.wait()
            try:
                await kernel.load(Independent)
                self.assertFalse(task.done())
                with self.assertRaises(ExceptionGroup) as failure:
                    await task
                self.assertIsInstance(failure.exception.exceptions[0], TimeoutError)
                await cancelled.wait()
                self.assertEqual(kernel.status("slow").error, "StartupTimeout")
                with self.assertRaises(RuntimeError):
                    await kernel.enable("slow")
            finally:
                permit.set()
            await released.wait()
            with self.assertRaises(LookupError):
                kernel.require(Service)
            self.assertIs(kernel.status("slow").state, State.FAILED)

    async def test_configuration_applies_by_section_after_timeout_or_disconnect(self):
        class Section(Record):
            value: int = 0

        with TemporaryDirectory() as directory:
            store = Store(Path(directory) / "settings.json", {"slow": Section, "fast": Section})
            entered, release, closed = (asyncio.Event() for _ in range(3))

            async def apply(section):
                entered.set()
                await release.wait()
                closed.set()

            unbind = store.bind("slow", apply=apply)
            settings = Settings(
                {Store: store}.__getitem__, lambda: {"slow": RuntimeSettings()}, apply_timeout=0.03
            )
            task = asyncio.create_task(settings.update("slow", {"value": 1}))
            await entered.wait()
            try:
                self.assertEqual(await settings.update("fast", {"value": 2}), {"value": 2})
                with self.assertRaises(ApplyFailed) as failure:
                    await task
                self.assertEqual(failure.exception.state["state"], "pending")
                with self.assertRaises(ValueError):
                    await settings.update("slow", {"value": 3})
                exiting = asyncio.create_task(unbind())
                await asyncio.sleep(0)
                self.assertFalse(exiting.done())
            finally:
                release.set()
            await exiting
            self.assertTrue(closed.is_set())
            self.assertEqual(store["slow"].value, 1)

    async def test_route_secret_follows_committed_slot_and_survives_reload(self):
        class Vault:
            def __init__(self):
                self.entries = {}

            def read(self, account):
                return self.entries.get(account, "")

            def write(self, account, value):
                if value:
                    self.entries[account] = value
                else:
                    self.entries.pop(account, None)

        opts = Options(
            "text",
            {"example": Preset("Example", "chat", "https://example.net/v1", "a")},
            {"chat": object()},
        )
        policy = RouteSettings(opts)
        vault = Vault()
        schemas = {"text": TextRoute}
        with TemporaryDirectory() as directory:
            path = Path(directory) / "settings.json"
            store = Store(path, schemas)
            route = TextRoute(provider="example", url="https://example.net/v1", model="a")
            vault.write(route.account("text"), "legacy")
            policy.save(store, route, None, vault)
            newer = route.model_copy(update={"model": "b"})
            with patch.object(Path, "replace", side_effect=OSError("fixture")):
                with self.assertRaisesRegex(ValueError, "当前凭据未改变"):
                    policy.save(store, newer, "staged", vault)
            self.assertEqual(store["text"].model, "a")
            self.assertEqual(vault.entries, {route.account("text"): "legacy"})
            policy.save(store, newer, "committed-secret", vault)
            self.assertNotIn("committed-secret", path.read_text(encoding="utf8"))
            reloaded = Store(path, schemas)
            self.assertEqual(
                opts.bind(vault, reloaded.credential_account).resolve(reloaded["text"])[1],
                "committed-secret",
            )
            self.assertEqual(reloaded["text"].model, "b")
            self.assertNotIn("_credential_slots", reloaded.snapshot())

    async def test_failed_renderer_retirement_blocks_target_and_fallback(self):
        appearance = Appearance(driver="old", fps=30)
        attempted = asyncio.Event()
        starts = []
        loop = asyncio.get_running_loop()

        class Old:
            def render(self, pose):
                return {}

            def close(self):
                loop.call_soon_threadsafe(attempted.set)
                raise OSError("fixture cleanup failed")

        def other():
            starts.append(True)
            return Old()

        stage = Stage(lambda: appearance, Performance(), Drivers())
        stage.register_driver(Driver("old", "Old", "old.js", Old))
        stage.register_driver(Driver("new", "New", "new.js", other))
        stage.register_driver(Driver("fallback", "Fallback", "fallback.js", other, fallback=True))
        run = asyncio.create_task(stage.run())
        try:
            with stage.subscribe() as frames:
                async with asyncio.timeout(2):
                    while (await frames.get()).module != "old.js":
                        pass
                    appearance = Appearance(driver="new", fps=30)
                    await attempted.wait()
                    while not stage.retirement_failed:
                        await asyncio.sleep(0)
                    self.assertEqual(starts, [])
                    self.assertEqual(stage.failed, set())
                    self.assertIsNotNone(stage.renderer)
        finally:
            run.cancel()
            await asyncio.gather(run, return_exceptions=True)
            with self.assertRaises(RetirementFailed):
                await stage.close()

    async def test_platform_revoke_checks_a_connection_without_an_active_room(self):
        entered, release = asyncio.Event(), asyncio.Event()

        async def connector(room, emit, status):
            entered.set()
            try:
                await asyncio.Future()
            finally:
                await release.wait()

        platforms = Platforms()
        remove = platforms.register(
            Platform("fixture", "Fixture", "direct", lambda _: None, connector)
        )
        session = Session(lambda *_: None, platforms, stop_timeout=0.03)
        await session.switch(Room(platform="fixture", room="1"))
        await entered.wait()
        try:
            with self.assertRaises(ValueError):
                await session.switch()
            self.assertIsNone(session.active)
            self.assertEqual(session.connection(), {"platform": "fixture", "phase": "retiring"})
            remove()
            with self.assertRaises(ValueError):
                await session.deactivate("fixture")
        finally:
            release.set()
            await session.close()
        self.assertIsNone(session.connection())
