from urllib.parse import quote

from .turn import Turn


class Gemini(Turn):
    def encode(self, route, key, stream):
        req = self.request
        model = route.model.removeprefix("models/")
        if req.output_schema and req.tools and model.startswith(("gemini-2.0-", "gemini-2.5-")):
            raise ValueError("此 Gemini 模型不能同时使用工具与结构化输出")
        body = {
            "contents": [
                {"role": "model" if m.role == "assistant" else "user", "parts": [{"text": m.text}]}
                for m in req.messages
            ]
        }
        contents = body["contents"]
        if pic := req.picture:
            contents[-1]["parts"].append(dict(inlineData=dict(mimeType=pic.mime, data=pic.data)))
        for batch in req.feedback_batches:
            calls = [{"text": batch.text}] if batch.text else []
            responses = []
            for alias, r in self.feedback(batch):
                part = dict(functionCall=dict(name=alias, args=r.arguments, id=r.id))
                if r.signature:
                    part["thoughtSignature"] = r.signature
                calls.append(part)
                responses.append(
                    dict(functionResponse=dict(name=alias, id=r.id, response={"result": r.result}))
                )
            if batch.after:
                responses.append({"text": batch.after})
            contents.extend([dict(role="model", parts=calls), dict(role="user", parts=responses)])
        if req.output_schema:
            body["generationConfig"] = dict(
                responseMimeType="application/json", responseJsonSchema=req.output_schema
            )
        if req.system:
            body["systemInstruction"] = {"parts": [{"text": req.system}]}
        if req.tools:
            body["tools"] = [{"functionDeclarations": self.declarations("parametersJsonSchema")}]
        method = "streamGenerateContent?alt=sse" if stream else "generateContent"
        return (
            f"{route.url}/models/{quote(model, safe='')}:{method}",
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
                        signature=part.get("thoughtSignature"),
                        identifier=call.get("id"),
                        arguments=call.get("args", {}),
                    )
                text.append(part.get("text", ""))
        return "".join(text)
