import asyncio
import unittest

from feina.playout import Playback
from feina.studio.broadcast import Broadcast


class Queue(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.time = 0
        self.spoken = []
        self.calls = []
        self.started = asyncio.Event()
        self.audio = Playback(lambda *_: None, self.send, lambda *_: None, lambda: self.time)
        self.queue = Broadcast(self.audio, lambda: self.synthesize, lambda: True, lambda *_: None)
        self.addAsyncCleanup(self.queue.close)

    def send(self, kind, body):
        if kind == "play":
            self.spoken.append(body["text"])

    async def synthesize(self, text):
        self.calls.append(text)
        if text == "fail":
            raise RuntimeError("private provider error")
        if text == "slow":
            self.started.set()
            try:
                await asyncio.sleep(120)
            except asyncio.CancelledError:
                pass
        return b"audio", "audio/wav"

    async def drain(self):
        async with asyncio.timeout(2):
            while self.queue.task:
                await asyncio.gather(self.queue.task, return_exceptions=True)

    async def test_pause_fifo_stale_receipt_and_expiry(self):
        first, second, third = [self.queue.enqueue(x, "neutral") for x in ("one", "two", "three")]
        await self.drain()
        self.audio.report(first, 0, "paused", 0, 0)
        self.time += 30
        self.audio.expire()
        self.assertEqual(self.calls, ["one"])
        self.audio.report(first, 1, "ended", 1, 0)
        await self.drain()
        self.assertEqual(self.audio.clip.id, second)
        self.audio.report(first, 2, "ended", 1, 0)
        self.assertEqual(self.calls, ["one", "two"])
        self.time += 30
        self.audio.expire()
        await self.drain()
        self.assertEqual(self.audio.clip.id, third)
        self.assertEqual(self.spoken, ["one", "two", "three"])

    async def test_removed_and_stopped_synthesis_never_plays(self):
        token = self.queue.enqueue("slow", "happy")
        self.queue.enqueue("second", "shy")
        await self.started.wait()
        self.queue.remove(token)
        await self.drain()
        self.assertEqual(self.spoken, ["second"])
        self.queue.stop()
        self.started.clear()
        self.queue.enqueue("slow", "happy")
        self.queue.enqueue("third", "happy")
        await self.started.wait()
        self.queue.stop()
        await asyncio.gather(*self.queue.workers)
        self.assertEqual(self.spoken, ["second"])
        self.assertFalse(self.queue.pending)

    async def test_queue_failure_skips_and_immediate_preserves_backlog(self):
        await self.queue.speak("old", "neutral")
        self.queue.enqueue("fail", "neutral")
        self.queue.enqueue("last", "happy")
        token = await self.queue.speak("urgent", "shy")
        self.audio.report(token, 0, "ended", 1, 0)
        await self.drain()
        self.assertEqual(self.spoken, ["old", "urgent", "last"])
        self.assertNotIn("private", self.queue.error)
        self.assertIn("跳过", self.queue.error)
        self.assertEqual(self.audio.clip.mood, "happy")

    async def test_bound_and_remove_stale(self):
        await self.queue.speak("active", "happy")
        ids = [self.queue.enqueue(str(i), "neutral") for i in range(self.queue.limit)]
        with self.assertRaises(ValueError):
            self.queue.enqueue("extra", "happy")
        self.queue.remove(ids[-1])
        with self.assertRaises(ValueError):
            self.queue.remove(ids[-1])
        self.assertEqual(self.calls, ["active"])

    async def test_cancelled_attempt_cannot_replace_a_restarted_line(self):
        ready = asyncio.Event()
        release = asyncio.Event()
        count = 0

        async def stubborn(text):
            nonlocal count
            if text == "delayed":
                count += 1
                if count == 1:
                    ready.set()
                    try:
                        await asyncio.sleep(120)
                    except asyncio.CancelledError:
                        await release.wait()
                        return b"old", "audio/wav"
                await asyncio.sleep(0.01)
            return b"new", "audio/wav"

        self.queue.bind = lambda: stubborn
        self.queue.enqueue("delayed", "neutral")
        await ready.wait()
        token = await self.queue.speak("interrupt", "happy")
        self.audio.report(token, 0, "ended", 1, 0)
        release.set()
        await self.drain()
        self.assertEqual(self.audio.clip.audio, b"new")
        self.assertEqual(self.spoken, ["interrupt", "delayed"])
