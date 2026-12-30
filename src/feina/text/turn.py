"""Assemble provider fragments before exposing any callable proposal."""

import json
import re
from dataclasses import dataclass
from uuid import uuid4

from jsonschema import Draft202012Validator

from .contracts import Proposal, Reply, Request
from .features import parse_result


@dataclass
class Partial:
    name: str = ""
    identifier: str = ""
    raw: str = ""
    arguments: dict | None = None
    signature: str | None = None


class Turn:
    def __init__(self, request: Request):
        self.request = request
        # Dotted registry paths are not legal identifiers on every protocol.
        self.functions = {
            f"f{i}_" + re.sub(r"[^a-zA-Z0-9_]", "_", fn.name)[:54]: fn
            for i, fn in enumerate(request.tools)
        }
        self.pending: dict[int, Partial] = {}
        self.reason = None
        self.parts: list[str] = []

    def feedback(self, batch):
        aliases = {fn.name: alias for alias, fn in self.functions.items()}
        for result in batch.results:
            alias = aliases.get(result.name)
            if not alias or not Draft202012Validator(self.functions[alias].parameters).is_valid(
                result.arguments
            ):
                raise ValueError("回传参数与当前工具声明不符")
            yield alias, result

    def declarations(self, schema_key="parameters"):
        return [
            dict(name=name, description=fn.description, **{schema_key: fn.parameters})
            for name, fn in self.functions.items()
        ]

    def fragment(self, index, *, name="", identifier="", arguments=None, signature=None):
        call = self.pending.setdefault(index, Partial())
        if signature:
            call.signature = signature
        if name:
            call.name += name
        if identifier:
            call.identifier = identifier
        if isinstance(arguments, str):
            call.raw += arguments
        elif arguments is not None:
            call.arguments = arguments

    def end_stream(self, route, terminated):
        pass

    def finish(self, streaming: bool) -> Reply:
        if streaming and not self.reason:
            raise ValueError("模型输出流提前结束，请重新生成")
        if self.reason in ("max_tokens", "length", "MAX_TOKENS"):
            raise ValueError("回复达到模型输出上限，请缩短问题")
        if self.reason not in (
            None,
            "end_turn",
            "tool_use",
            "stop_sequence",
            "stop",
            "tool_calls",
            "STOP",
        ):
            raise ValueError("模型未正常完成回复")
        calls = []
        for _, part in sorted(self.pending.items()):
            fn = self.functions.get(part.name)
            if not fn:
                raise ValueError("模型提议了未声明的工具")
            try:
                args = json.loads(part.raw) if part.raw else part.arguments
                json.dumps(args, allow_nan=False)
            except ValueError as exc:
                raise ValueError("模型工具参数不是完整的 JSON") from exc
            if not isinstance(args, dict) or not Draft202012Validator(fn.parameters).is_valid(args):
                raise ValueError("模型工具参数不符合声明")
            calls.append(Proposal(part.identifier or uuid4().hex, fn.name, args, part.signature))
        if len({c.id for c in calls}) != len(calls):
            raise ValueError("模型返回了重复的调用标识")
        if self.reason in ("tool_calls", "tool_use") and not calls:
            raise ValueError("模型未返回工具参数")
        text = "".join(self.parts)
        if not calls and not text.strip():
            raise ValueError("服务未返回文本")
        structured = (
            parse_result(text, self.request.output_schema)
            if self.request.output_schema and not calls
            else None
        )
        return Reply(text, tuple(calls), structured)
