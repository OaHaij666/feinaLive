import asyncio
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from feina.config import Record, Store
from feina.config.catalog import Catalog
from feina.live import Room, Session
from feina.text import providers
from feina.tools import Registry, Tool


class ExampleSettings(Record):
    value: int = 0


class MemoryVault:
    def read(self, account):
        return ""

    def write(self, account, value):
        pass


class Contracts(unittest.IsolatedAsyncioTestCase):
    def test_store_snapshot_and_conditional_replace(self):
        with TemporaryDirectory() as folder:
            store = Store(Path(folder) / "settings.json", {"example": ExampleSettings})
            expected = store.snapshot()["example"]
            saved = store.compare_and_replace("example", expected, {"value": 3})
            self.assertEqual(saved.value, 3)
            self.assertIsNone(store.compare_and_replace("example", expected, {"value": 4}))
            self.assertEqual(store.snapshot()["example"], {"value": 3})

    def test_provider_descriptor_exposes_stable_features(self):
        catalog = Catalog("text", providers.PRESETS, {"none": object()}, MemoryVault())
        descriptor = catalog.describe()["openai"]
        self.assertEqual(descriptor["protocol"], "chat")
        self.assertIn("stream", descriptor["features"])
        self.assertIn("vision", descriptor["features"])
        self.assertTrue(descriptor["needs_key"])

    async def test_registry_groups_and_names(self):
        registry = Registry()
        schema = {"type": "object", "additionalProperties": False}

        async def run(_):
            return {"ok": True}

        registry.replace("widget", [Tool("ping", "测试工具", schema, run)])
        self.assertEqual(registry.groups(), {"widget": 1})
        self.assertEqual(registry.names(), ("widget.ping",))
        self.assertEqual(registry.describe(group="widget")[0]["name"], "widget.ping")
        self.assertEqual(await registry.invoke("widget.ping", {}, manual=True), {"ok": True})

    async def test_session_close_cancels_connector_and_clears_room(self):
        entered = asyncio.Event()
        release = asyncio.Event()
        messages = []

        async def connector(_room, _emit, _status):
            entered.set()
            await release.wait()

        session = Session(
            lambda kind, value: messages.append((kind, value)), {"bilibili": connector}
        )
        await session.switch(Room(platform="bilibili", room="123"))
        await asyncio.wait_for(entered.wait(), timeout=1)
        await session.close()
        self.assertIsNone(session.active)
        self.assertEqual(session.state()["history"], [])
        self.assertEqual(session.state()["counts"], {})
        release.set()


if __name__ == "__main__":
    unittest.main()
