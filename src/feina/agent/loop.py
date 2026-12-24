"""A replaceable model → tools → model policy."""

import json
from copy import deepcopy

from feina.contracts.agent import Exchange, Model, Turn
from feina.contracts.tools import ToolCalls


class DefaultLoop:
    def __init__(self, model: Model, tools: ToolCalls):
        self.model = model
        self.tools = tools

    async def run(self, turn: Turn) -> str:
        exchanges = ()
        while True:
            prompt = await turn.prepare(exchanges)
            answer = await self.model.decide(prompt)
            turn.checkpoint()
            if not answer.calls:
                if not answer.text.strip():
                    raise ValueError("empty model reply")
                if await turn.stopping(answer.text):
                    return answer.text
                exchanges = ()
                continue
            turn.admit(answer.calls)
            results = []
            for call in answer.calls:
                turn.checkpoint()
                value = await self.tools.invoke(call.name, deepcopy(call.arguments), manual=False)
                turn.checkpoint()
                text = (
                    value
                    if isinstance(value, str) and value
                    else json.dumps(value, ensure_ascii=False, allow_nan=False)
                )
                if len(text) > 32000:
                    raise ValueError("tool result too large")
                results.append(text)
            exchanges = (*prompt.exchanges, Exchange(answer, tuple(results)))
