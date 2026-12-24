import json
import tempfile
import unittest
from pathlib import Path

from pydantic import ValidationError

from feina.config import Record, Store
from feina.config.catalog import Credentials
from feina.kernel import Kernel, Plugin
from feina.plugins.base import Configuration, CredentialsPlugin, environment, schemas_for


class Demo(Record):
    enabled: bool = True


class Feature(Plugin):
    id = "feature"
    sections = {"demo": Demo}

    async def setup(self, ctx):
        pass


class ConfigurationTests(unittest.IsolatedAsyncioTestCase):
    def test_section_ownership(self):
        self.assertEqual(schemas_for((Feature,)), {"demo": Demo})
        with self.assertRaisesRegex(ValueError, "demo"):
            schemas_for((Feature, Feature))

    async def test_config_survives_removal_and_old_store_cannot_overwrite(self):
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            path = base / "settings.json"
            absent = {"layout": {"theme": "sky"}}
            path.write_text(json.dumps(absent), encoding="utf8")
            async with Kernel() as kernel:
                await kernel.load(Configuration)
                await kernel.load(CredentialsPlugin)
                await kernel.load(environment(base, base, {}, schemas_for([Feature])))
                first = kernel.require(Store)
                vault = kernel.require(Credentials)
                self.assertEqual(first.snapshot(), {"demo": {"enabled": True}})
                with self.assertRaises(ValidationError):
                    first.replace("demo", {"secret": "no"})
                first.replace("demo", {"enabled": False})
                self.assertEqual(json.loads(path.read_text()), {**absent, **first.snapshot()})
                await kernel.disable("configuration")
                self.assertIs(vault, kernel.require(Credentials))
                await kernel.enable("configuration")
                second = kernel.require(Store)
                self.assertIsNot(first, second)
                self.assertFalse(second["demo"].enabled)
                with self.assertRaises(RuntimeError):
                    first.replace("demo", {})
                await kernel.disable("credentials")
                self.assertIs(second, kernel.require(Store))
                await kernel.enable("credentials")
                self.assertIsNot(kernel.require(Credentials), vault)
