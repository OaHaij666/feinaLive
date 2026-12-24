"""Offline demonstration. Run with PYTHONPATH=src and Python 3.12, even with -S."""

import asyncio
import json

from feina.contracts.agent import Answer, Call, Harness, Model, Prompt
from feina.contracts.tools import ToolCalls
from feina.kernel import Kernel, Plugin
from feina.plugins.agent import DefaultLoopPlugin, HarnessPlugin


class Calculator(Plugin):
    id = "calculator"
    provides = (ToolCalls,)

    async def setup(self, ctx):
        ctx.provide(ToolCalls, self)

    async def invoke(self, name, args, *, manual=False):
        if name != "math.add":
            raise LookupError(name)
        return args["left"] + args["right"]


class ScriptedModel(Plugin):
    id = "scripted-model"
    provides = (Model,)

    async def setup(self, ctx):
        ctx.provide(Model, self)

    async def decide(self, prompt: Prompt) -> Answer:
        if prompt.exchanges:
            value = json.loads(prompt.exchanges[-1].results[0])
            return Answer(f"{prompt.input} = {value}")
        left, right = map(int, prompt.input.split("+"))
        call = Call("sum", "math.add", {"left": left, "right": right})
        return Answer("", (call,))


async def main():
    async with Kernel() as kernel:
        for plugin in (HarnessPlugin, DefaultLoopPlugin, Calculator, ScriptedModel):
            await kernel.load(plugin)
        session = kernel.require(Harness).open()
        print(await session.followup("19 + 23"))
        print(" -> ".join(entry.kind for entry in session.log))
        await session.close()


if __name__ == "__main__":
    asyncio.run(main())
