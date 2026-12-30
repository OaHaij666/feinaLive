"""Input features negotiated for a single explicitly submitted model turn."""

import base64
import io
import json
from typing import Literal

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError
from PIL import Image
from pydantic import Field, model_validator

from feina.config import Record

Feature = Literal["stream", "tools", "vision", "structured"]


class Picture(Record):
    mime: Literal["image/png", "image/jpeg", "image/webp"]
    data: str = Field(min_length=1, max_length=5600000)

    @model_validator(mode="after")
    def check(self):
        try:
            raw = base64.b64decode(self.data, validate=True)
            with Image.open(io.BytesIO(raw)) as im:
                if (
                    im.width * im.height > 16_000_000
                    or Image.MIME.get(im.format) != self.mime
                    or len(raw) > 4 * 1024 * 1024
                ):
                    raise ValueError
                im.verify()
        except (OSError, ValueError, Image.DecompressionBombError, SyntaxError) as exc:
            raise ValueError("图片无效或超过 4 MiB、1600 万像素限制") from exc
        return self


class ToolResult(Record):
    id: str = Field(min_length=1, max_length=256)
    name: str = Field(min_length=1, max_length=256)
    arguments: dict
    result: str = Field(min_length=1, max_length=32000)
    signature: str | None = Field(default=None, max_length=64000)


def check_schema(schema):
    if schema is None:
        return
    if schema.get("type") != "object" or len(json.dumps(schema)) > 32000:
        raise ValueError("结构化输出需要对象类型的 JSON Schema")

    def check(value):
        if isinstance(value, dict):
            if any(k in value for k in ("$ref", "$dynamicRef", "$recursiveRef")):
                raise ValueError("请使用内联结构定义")
            for child in value.values():
                check(child)
        if isinstance(value, list):
            for child in value:
                check(child)

    check(schema)
    try:
        Draft202012Validator.check_schema(schema)
    except SchemaError as exc:
        raise ValueError("结构化输出定义无效") from exc


def closed_schema(schema, *, require_all=False):
    """Check object constraints at schema nodes, including nested array/union branches."""

    def visit(node):
        if not isinstance(node, dict):
            return
        if node.get("type") == "object" or "properties" in node:
            if node.get("additionalProperties") is not False:
                raise ValueError("所选模型要求对象 Schema 设置 additionalProperties: false")
            if require_all and set(node.get("properties", {})) != set(node.get("required", [])):
                raise ValueError("所选模型要求严格 Schema 将所有属性列入 required")
        for key in ("properties", "patternProperties", "$defs", "dependentSchemas"):
            for child in node.get(key, {}).values():
                visit(child)
        for key in ("items", "not", "if", "then", "else", "contains", "additionalProperties"):
            visit(node.get(key))
        for key in ("anyOf", "allOf", "oneOf", "prefixItems"):
            for child in node.get(key, []):
                visit(child)

    visit(schema)


def parse_result(raw, schema):
    try:
        value = json.loads(raw)
        json.dumps(value, allow_nan=False)
        if not Draft202012Validator(schema).is_valid(value):
            raise ValueError
    except ValueError as exc:
        raise ValueError("回复未通过结构化输出校验") from exc
    return value
