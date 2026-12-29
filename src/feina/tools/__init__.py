from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError

from .policy import Execution, Rules, ToolDenied


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    schema: dict
    run: Callable[[dict], Awaitable]
    readonly: bool = False


class Registry:
    def __init__(self, settings=Rules, *, allow=None, completed=None):
        self.allow = allow
        self.completed = completed
        self.closed = False
        self.execution = Execution(settings)
        self._groups = {}

    def replace(self, group, tools):
        if self.closed:
            raise RuntimeError("工具目录已关闭")
        tools = tuple(tools)
        self.validate((t.name, t.schema) for t in tools)
        self._groups[group] = {group + "." + t.name: t for t in tools}

    @staticmethod
    def validate(declarations):
        names = set()
        for name, schema in declarations:
            try:
                Draft202012Validator.check_schema(schema)
            except SchemaError as exc:
                raise ValueError("无效的工具参数声明") from exc
            if name in names:
                raise ValueError("工具名称重复")
            names.add(name)

    def remove(self, group):
        self._groups.pop(group, None)

    async def retire(self, *groups):
        for group in groups:
            self.remove(group)
        await self.execution.drain(groups)

    async def close(self):
        self.closed = True
        self._groups.clear()
        await self.execution.drain()

    def groups(self):
        return {group: len(tools) for group, tools in self._groups.items()}

    def names(self):
        return tuple(sorted(name for group in self._groups.values() for name in group))

    def readonly(self):
        return {
            name
            for group in self._groups.values()
            for name, tool in group.items()
            if tool.readonly and self.execution.settings().get(name).access == "enabled"
        }

    def describe(self, *, include_restricted=False, group=None):
        rules = self.execution.settings()
        groups = {group: self._groups.get(group, {})} if group is not None else self._groups
        return [
            dict(name=name, description=t.description, schema=t.schema)
            for tools in groups.values()
            for name, t in tools.items()
            if include_restricted or rules.get(name).access == "enabled"
        ]

    async def invoke(self, name, args, *, manual=False, guard=None, before_call=None):
        if self.closed:
            raise ValueError("工具目录已关闭")
        group = next((k for k, tools in self._groups.items() if name in tools), None)
        candidate = self._groups.get(group, {}).get(name)
        if self.allow and not await self.allow(name, manual):
            raise ToolDenied("工具调用被策略拒绝")

        def resolve(key, arguments):
            if guard is not None:
                guard()
            # Never redirect a request across a disconnect or replacement during a guard.
            if not candidate or self._groups.get(group, {}).get(key) is not candidate:
                raise ValueError("工具不可用，请刷新目录")
            if not Draft202012Validator(candidate.schema).is_valid(arguments):
                raise ValueError("参数不符合工具声明")
            return group, candidate

        result = await self.execution.run(name, resolve, args, manual, before_call=before_call)
        if self.completed and not self.closed:
            await self.completed(name)
        return result

    def status(self):
        return dict(
            active=dict(self.execution.active),
            recent=list(self.execution.recent),
            rules=self.execution.settings().model_dump(),
            groups=self.groups(),
        )
