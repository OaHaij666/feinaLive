import json

from .features import closed_schema
from .turn import Turn


class Chat(Turn):
    def assistant_metadata(self, batch, route):
        return {}

    def reply_format(self, route):
        schema = self.request.output_schema
        spec = dict(name="reply", schema=schema)
        if route.provider == "openai":
            closed_schema(schema, require_all=True)
            spec["strict"] = True
        return dict(type="json_schema", json_schema=spec)

    def end_stream(self, route, terminated):
        if not terminated and (route.provider == "openai" or self.pending):
            raise ValueError("模型输出流提前结束，请重新生成")

    def encode(self, route, key, stream):
        req = self.request
        messages = [{"role": "system", "content": req.system}] if req.system else []
        messages.extend({"role": m.role, "content": m.text} for m in req.messages)
        if pic := req.picture:
            messages[-1]["content"] = [
                dict(type="text", text=messages[-1]["content"]),
                dict(type="image_url", image_url={"url": f"data:{pic.mime};base64,{pic.data}"}),
            ]
        for batch in req.feedback_batches:
            calls = [
                dict(
                    id=r.id,
                    type="function",
                    function=dict(name=name, arguments=json.dumps(r.arguments, ensure_ascii=False)),
                )
                for name, r in self.feedback(batch)
            ]
            messages.append(
                dict(
                    role="assistant",
                    tool_calls=calls,
                    **self.assistant_metadata(batch, route),
                    **({"content": batch.text} if batch.text else {}),
                )
            )
            messages.extend(
                dict(role="tool", tool_call_id=r.id, content=r.result) for r in batch.results
            )
            if batch.after:
                messages.append(dict(role="user", content=batch.after))
        body = dict(model=route.model, messages=messages)
        if route.provider == "openai" and route.model.startswith("gpt-6") and req.tools:
            body["reasoning_effort"] = "none"
        if req.output_schema:
            body["response_format"] = self.reply_format(route)
        if stream:
            body["stream"] = True
        if req.tools:
            body["tools"] = [{"type": "function", "function": fn} for fn in self.declarations()]
        headers = {"Authorization": "Bearer " + key} if key else {}
        return route.url + "/chat/completions", headers, body

    def decode_metadata(self, delta):
        pass

    def decode(self, data, stream):
        for choice in data["choices"]:
            if choice.get("index", 0) != 0:
                continue
            delta = choice["delta" if stream else "message"]
            if choice.get("finish_reason"):
                self.reason = choice["finish_reason"]
            self.decode_metadata(delta)
            for i, call in enumerate(delta.get("tool_calls") or []):
                fn = call.get("function", {})
                self.fragment(
                    call.get("index", i),
                    name=fn.get("name"),
                    identifier=call.get("id"),
                    arguments=fn.get("arguments"),
                )
            return delta.get("content") or ""
        return ""
