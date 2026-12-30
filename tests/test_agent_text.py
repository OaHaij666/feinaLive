import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from feina import text
from feina.config import Store
from feina.contracts.agent import Harness
from feina.contracts.tools import BeforeToolExecution
from feina.kernel import Kernel, Plugin
from feina.plugins.agent import DefaultLoopPlugin, HarnessPlugin
from feina.plugins.agent_text import TextModelPlugin
from feina.plugins.base import Configuration, environment, schemas_for
from feina.plugins.tools import SystemTools, ToolsPlugin
from feina.text.providers import TextRoute


class Integration(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.kernel = await self.enterAsyncContext(Kernel())
        self.requests = []
        self.automatic = []
        owner = self

        class Local(Plugin):
            id = "fixture"
            provides = (text.Generator,)

            async def setup(self, ctx):
                ctx.provide(text.Generator, self)
                ctx.hook(BeforeToolExecution, self.allow)

            def allow(self, request):
                owner.automatic.append(not request.manual)
                return True

            async def complete(self, request):
                owner.requests.append(request)
                i = len(request.batches)
                if i == 2:
                    return text.Reply("finished")
                return text.Reply(
                    "checking", (text.Proposal(f"call{i}", "system.time", {}, f"sig{i}"),)
                )

        for plugin in (
            Configuration,
            environment(root, root, {}, schemas_for([ToolsPlugin])),
            ToolsPlugin,
            SystemTools,
            Local,
            TextModelPlugin,
            DefaultLoopPlugin,
            HarnessPlugin,
        ):
            await self.kernel.load(plugin)
        self.session = self.kernel.require(Harness).open()

    async def test_two_batches_on_three_protocols(self):
        self.assertEqual(await self.session.followup("time"), "finished")
        self.assertEqual(self.automatic, [True, True])
        request = self.requests[-1]

        def encode(protocol, provider):
            route = TextRoute(provider=provider, model="local", url="http://localhost")
            return text.PROTOCOLS[protocol](request).encode(route, "", False)[2]

        chat = encode("chat", "custom")["messages"]
        self.assertEqual(
            [m["role"] for m in chat], ["user", "assistant", "tool", "assistant", "tool"]
        )
        self.assertEqual([chat[i]["tool_call_id"] for i in [2, 4]], ["call0", "call1"])
        messages = encode("messages", "claude")["messages"]
        self.assertEqual(
            [messages[i]["content"][0]["tool_use_id"] for i in [2, 4]], ["call0", "call1"]
        )
        gemini = encode("gemini", "gemini")["contents"]
        self.assertEqual(
            [gemini[i]["parts"][-1]["thoughtSignature"] for i in [1, 3]], ["sig0", "sig1"]
        )

    async def test_manual_tool_neither_advertised_nor_executed(self):
        self.kernel.require(Store).replace(
            "tools", {"overrides": {"system.time": {"access": "manual"}}}
        )
        with self.assertRaises(ValueError):
            await self.session.followup("go")
        self.assertFalse(self.requests[0].tools)
        self.assertEqual(self.automatic, [True])
