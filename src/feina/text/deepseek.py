import json
from dataclasses import replace

from .chat import Chat


class DeepSeek(Chat):
    def __init__(self, request):
        super().__init__(request)
        self.reasoning = ""
        self.scope = ""

    def encode(self, route, key, stream):
        if self.request.picture:
            raise ValueError("DeepSeek 当前路由不支持图片输入")
        self.scope = f"deepseek:{route.account('text')}:{route.model}"
        url, headers, body = super().encode(route, key, stream)
        if self.request.output_schema:
            instruction = "Return a JSON object following this schema: " + json.dumps(
                self.request.output_schema, ensure_ascii=False
            )
            body["messages"].insert(0, {"role": "system", "content": instruction})
        # The manual tool feedback API does not replay a model's private turn state.
        if (
            self.request.results
            or self.request.manual_results
            or any(batch.continuation is None for batch in self.request.feedback_batches)
        ):
            body["thinking"] = {"type": "disabled"}
        return url, headers, body

    def reply_format(self, route):
        return {"type": "json_object"}

    def assistant_metadata(self, batch, route):
        if not batch.continuation:
            return {}
        scope, reasoning = batch.continuation
        if scope != self.scope:
            raise ValueError("模型路由已变化，请重新开始这一轮")
        return {"reasoning_content": reasoning}

    def decode_metadata(self, delta):
        if reason := delta.get("reasoning_content"):
            if not isinstance(reason, str) or len(self.reasoning) + len(reason) > 256000:
                raise ValueError("模型续轮数据超限或格式错误")
            self.reasoning += reason

    def end_stream(self, route, terminated):
        if not terminated:
            raise ValueError("模型输出流提前结束，请重新生成")

    def finish(self, streaming):
        reply = super().finish(streaming)
        if not reply.calls:
            return reply
        return replace(reply, continuation=(self.scope, self.reasoning))
