import asyncio
import unittest

from feina.tools import Registry, Rules, Tool
from feina.tools.policy import UnknownOutcome


class Retirement(unittest.IsolatedAsyncioTestCase):
    async def test_withdraw_first_then_drain_only_that_group(self):
        entered, release = asyncio.Event(), asyncio.Event()
        calls = []

        async def run(args):
            calls.append(args)
            entered.set()
            await release.wait()
            return "finished"

        async with asyncio.timeout(3):
            registry = Registry()
            for group in ("mcp.one", "mcp.two"):
                registry.replace(group, [Tool("do", "", {}, run)])
            active = asyncio.create_task(registry.invoke("mcp.one.do", {}))
            await entered.wait()
            stop = asyncio.create_task(registry.retire("mcp.one"))
            await asyncio.sleep(0)
            self.assertFalse(stop.done())
            self.assertEqual(registry.names(), ("mcp.two.do",))
            with self.assertRaises(ValueError):
                await registry.invoke("mcp.one.do", {})
            await registry.retire("mcp.two")
            release.set()
            await stop
            self.assertEqual(await active, "finished")
            self.assertEqual(calls, [{}])

    async def test_timeout_keeps_slot_until_uncooperative_worker_exits(self):
        entered, release = asyncio.Event(), asyncio.Event()

        async def stubborn(args):
            entered.set()
            try:
                await asyncio.Future()
            except asyncio.CancelledError:
                await release.wait()

        registry = Registry(lambda: Rules(overrides={"a.do": {"seconds": 0.1}}))
        registry.replace("a", [Tool("do", "", {}, stubborn)])
        async with asyncio.timeout(3):
            try:
                call = asyncio.create_task(registry.invoke("a.do", {}))
                await entered.wait()
                with self.assertRaises(UnknownOutcome):
                    await call
                self.assertEqual(registry.status()["active"], {"a.do": 1})
                with self.assertRaises(RuntimeError):
                    await registry.retire("a")
                self.assertEqual(registry.names(), ())
            finally:
                release.set()
                await asyncio.sleep(0)
                await asyncio.sleep(0)
            self.assertFalse(registry.status()["active"])

    async def test_policy_cannot_forward_a_call_to_a_replacement(self):
        async def changed(name, manual):
            registry.replace("ui", [Tool("do", "", {}, unexpected)])
            return True

        async def unexpected(args):
            self.fail("a retired call must not run")

        registry = Registry(allow=changed)
        registry.replace("ui", [Tool("do", "", {}, unexpected)])
        with self.assertRaises(ValueError):
            await registry.invoke("ui.do", {})
