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
