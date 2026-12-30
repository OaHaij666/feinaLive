from .features import closed_schema
from .turn import Turn


class Messages(Turn):
    stopped = False

    def encode(self, route, key, stream):
        req = self.request
        body = dict(
            model=route.model,
            system=req.system,
            max_tokens=1024,
            messages=[{"role": m.role, "content": m.text} for m in req.messages],
        )
        history = body["messages"]
        if pic := req.picture:
            history[-1]["content"] = [
                dict(type="image", source=dict(type="base64", media_type=pic.mime, data=pic.data)),
                dict(type="text", text=history[-1]["content"]),
            ]
        for batch in req.feedback_batches:
            history.append(
                dict(
                    role="assistant",
                    content=[
                        dict(type="tool_use", id=r.id, name=n, input=r.arguments)
                        for n, r in self.feedback(batch)
                    ],
                )
            )
            if batch.text:
                history[-1]["content"].insert(0, dict(type="text", text=batch.text))
            history.append(
                dict(
                    role="user",
                    content=[
                        dict(type="tool_result", tool_use_id=r.id, content=r.result)
                        for r in batch.results
                    ],
                )
            )
            if batch.after:
                history[-1]["content"].append(dict(type="text", text=batch.after))
        if req.output_schema:
            closed_schema(req.output_schema)
            body["output_config"] = {"format": dict(type="json_schema", schema=req.output_schema)}
        if stream:
            body["stream"] = True
        if req.tools:
            body["tools"] = self.declarations("input_schema")
        return route.url + "/messages", {"x-api-key": key, "anthropic-version": "2023-06-01"}, body

    def block(self, i, block):
        if block["type"] == "tool_use":
            self.fragment(i, name=block["name"], identifier=block["id"], arguments=block["input"])
        return block["text"] if block["type"] == "text" else ""

    def decode(self, data, stream):
        if not stream:
            self.reason = data.get("stop_reason")
            return "".join(self.block(i, b) for i, b in enumerate(data["content"]))
        match data["type"]:
            case "content_block_start":
                return self.block(data["index"], data["content_block"])
            case "content_block_delta":
                delta = data["delta"]
                if delta["type"] == "text_delta":
                    return delta["text"]
                if delta["type"] == "input_json_delta":
                    self.fragment(data["index"], arguments=delta["partial_json"])
            case "message_delta":
                self.reason = data["delta"].get("stop_reason") or self.reason
            case "message_stop":
                self.stopped = True
        return ""

    def finish(self, streaming):
        if streaming and not self.stopped:
            raise ValueError("模型输出流提前结束，请重新生成")
        return super().finish(streaming)
