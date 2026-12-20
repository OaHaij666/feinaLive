from urllib.parse import quote

from .turn import Turn


class Gemini(Turn):
    def encode(self, route, key, stream):
        req = self.request
        body = {
            "contents": [
                {"role": "model" if m.role == "assistant" else "user", "parts": [{"text": m.text}]}
                for m in req.messages
            ]
        }
        if req.system:
            body["systemInstruction"] = {"parts": [{"text": req.system}]}
        if req.tools:
            body["tools"] = [{"functionDeclarations": self.declarations("parametersJsonSchema")}]
        method = "streamGenerateContent?alt=sse" if stream else "generateContent"
        return (
            f"{route.url}/models/{quote(route.model, safe='')}:{method}",
            {"x-goog-api-key": key},
            body,
        )

    def decode(self, data, stream):
        if data.get("promptFeedback", {}).get("blockReason"):
            raise ValueError("模型服务未接受本次输入")
        text = []
        for candidate in data.get("candidates", []):
            if candidate.get("index", 0) != 0:
                continue
            self.reason = candidate.get("finishReason") or self.reason
            for part in candidate.get("content", {}).get("parts", []):
                if part.get("thought"):
                    continue
                if "functionCall" in part:
                    call = part["functionCall"]
                    self.fragment(
                        len(self.pending),
                        name=call["name"],
                        identifier=call.get("id"),
                        arguments=call.get("args", {}),
                    )
                text.append(part.get("text", ""))
        return "".join(text)
