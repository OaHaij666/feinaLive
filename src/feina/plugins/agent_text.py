"""Translate a generic step into the application's existing text and tool contracts."""

from feina import text
from feina.contracts.agent import Answer, Call, Model, Prompt
from feina.kernel import Plugin
from feina.tools import Registry


def batch(exchange):
    return text.ToolBatch(
        tuple(
            text.ToolResult(
                id=call.id,
                name=call.name,
                arguments=call.arguments,
                result=result,
                signature=call.signature,
            )
            for call, result in zip(exchange.answer.calls, exchange.results, strict=True)
        ),
        exchange.answer.text,
        "\n".join(exchange.after),
        exchange.answer.continuation,
    )


class TextModel:
    def __init__(self, generator: text.Generator, registry: Registry):
        self.generator = generator
        self.registry = registry

    async def decide(self, prompt: Prompt) -> Answer:
        messages = []
        for question, answer in prompt.history:
            messages.extend(
                [
                    text.Message(role="user", text=question),
                    text.Message(role="assistant", text=answer),
                ]
            )
        messages.append(text.Message(role="user", text="\n".join((prompt.input, *prompt.notes))))
        tools = tuple(
            text.Function(t["name"], t["description"], t["schema"])
            for t in self.registry.describe()
            if prompt.tools is None or t["name"] in prompt.tools
        )
        request = text.Request(
            tuple(messages),
            prompt.system,
            tools,
            batches=tuple(map(batch, prompt.exchanges)),
            model_id=prompt.model_id,
        )
        reply = await self.generator.complete(request)
        return Answer(
            reply.text,
            tuple(Call(c.id, c.name, c.arguments, c.signature) for c in reply.calls),
            reply.continuation,
        )


class TextModelPlugin(Plugin):
    id = "agent-text"
    requires = (text.Generator, Registry)
    provides = (Model,)

    async def setup(self, ctx):
        ctx.provide(Model, TextModel(ctx.require(text.Generator), ctx.require(Registry)))
