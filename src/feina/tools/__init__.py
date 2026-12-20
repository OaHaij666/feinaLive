from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError

from .policy import Execution, Rules


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    schema: dict
    run: Callable[[dict], Awaitable]


class Registry:
    def __init__(self, settings=Rules):
        self.execution = Execution(settings)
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

    def groups(self):
        return {group: len(tools) for group, tools in self._groups.items()}

    def names(self):
        return tuple(sorted(name for group in self._groups.values() for name in group))

    def describe(self, *, include_restricted=False, group=None):
        rules = self.execution.settings()
        groups = {group: self._groups.get(group, {})} if group is not None else self._groups
        return [
            dict(name=name, description=t.description, schema=t.schema)
            for tools in groups.values()
            for name, t in tools.items()
            if include_restricted or rules.get(name).access == "enabled"
        ]

    def _resolve(self, name, args):
        tool = next((g[name] for g in self._groups.values() if name in g), None)
        if not tool:
            raise ValueError("工具不可用，请刷新目录")
        if not Draft202012Validator(tool.schema).is_valid(args):
            raise ValueError("参数不符合工具声明")
        return tool

    async def invoke(self, name, args, *, manual=False):
        return await self.execution.run(name, self._resolve, args, manual)

    def status(self):
        return dict(
            active=dict(self.execution.active),
            recent=list(self.execution.recent),
            rules=self.execution.settings().model_dump(),
            groups=self.groups(),
        )
