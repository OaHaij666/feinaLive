from .turn import Turn


class Chat(Turn):
    def encode(self, route, key, stream):
        req = self.request
        messages = [{"role": "system", "content": req.system}] if req.system else []
        messages.extend({"role": m.role, "content": m.text} for m in req.messages)
        body = dict(model=route.model, messages=messages)
        if stream:
            body["stream"] = True
        if req.tools:
            body["tools"] = [{"type": "function", "function": fn} for fn in self.declarations()]
        headers = {"Authorization": "Bearer " + key} if key else {}
        return route.url + "/chat/completions", headers, body

    def decode(self, data, stream):
        for choice in data["choices"]:
            if choice.get("index", 0) != 0:
                continue
            delta = choice["delta" if stream else "message"]
            if choice.get("finish_reason"):
                self.reason = choice["finish_reason"]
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
