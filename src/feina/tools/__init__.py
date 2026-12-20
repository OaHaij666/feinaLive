import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    schema: dict
    run: Callable[[dict], Awaitable]


class Registry:
    def __init__(self):
        self._groups = {}

    def replace(self, group, tools):
        validated = {}
        for tool in tools:
            try:
                Draft202012Validator.check_schema(tool.schema)
            except SchemaError as exc:
                raise ValueError("无效的工具参数声明") from exc
            key = group + "." + tool.name
            if key in validated:
                raise ValueError("工具名称重复")
            validated[key] = tool
        self._groups[group] = validated

    def remove(self, group):
        self._groups.pop(group, None)

    def describe(self):
        return [
            dict(name=name, description=t.description, schema=t.schema)
            for group in self._groups.values()
            for name, t in group.items()
        ]

    async def invoke(self, name, args):
        tool = next((g[name] for g in self._groups.values() if name in g), None)
        if not tool:
            raise ValueError("工具不可用，请刷新目录")
        if not Draft202012Validator(tool.schema).is_valid(args):
            raise ValueError("参数不符合工具声明")
        async with asyncio.timeout(20):
            return await tool.run(args)
