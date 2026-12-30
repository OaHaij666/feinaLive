import asyncio
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from feina.avatar import Appearance, Performance
from feina.avatar.drivers import Driver, Drivers
from feina.avatar.stage import Stage
from feina.kernel import Kernel, Plugin, State
from feina.playout import Playback
from feina.studio.library import Library
from feina.studio.screens import Screens
from feina.studio.video import GameVideo, VideoSource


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
