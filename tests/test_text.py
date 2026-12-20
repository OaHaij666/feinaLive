import json
import unittest
from unittest.mock import Mock

import httpx

from feina import text
from feina.config.catalog import Catalog


def events(*items):
    return httpx.Response(
        200,
        headers={"Content-Type": "text/event-stream; charset=utf-8"},
        text=": ping\r\n\r\n"
        + "".join("data: " + json.dumps(item, ensure_ascii=False) + "\r\n\r\n" for item in items)
        + "data: [DONE]\n\n",
    )


def choice(delta, reason=None):
    return {"choices": [{"index": 0, "delta": delta, "finish_reason": reason}]}


class Generation(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.request = text.Request(
            (
                text.Message(role="user", text="前文"),
                text.Message(role="assistant", text="回复"),
                text.Message(role="user", text="打开计时器"),
            ),
            "主持人",
            (
                text.Function(
                    "ui.timer.start",
                    "计时",
                    {
                        "type": "object",
                        "properties": {"seconds": {"type": "integer"}},
                        "required": ["seconds"],
                    },
                ),
            ),
        )

    async def service(self, provider, handler):
        catalog = Catalog("text", text.PRESETS, text.PROTOCOLS, Mock(read=lambda _: "test"))
        opt = text.PRESETS[provider]
        route = text.TextRoute(provider=provider, model=opt.model, url=opt.url)
        client = await self.enterAsyncContext(
            httpx.AsyncClient(transport=httpx.MockTransport(handler))
        )
        return text.Generation(client, lambda: route, catalog)

    async def test_streamed_calls(self):
        def respond(req):
            data = json.loads(req.content)
            if "contents" in data:
                self.assertIn("streamGenerateContent?alt=sse", str(req.url))
                self.assertEqual(data["contents"][1]["role"], "model")
                name = data["tools"][0]["functionDeclarations"][0]["name"]
                return events(
                    {
                        "candidates": [
                            {
                                "content": {
                                    "parts": [{"text": "隐藏", "thought": True}, {"text": "好"}]
                                }
                            }
                        ]
                    },
                    {
                        "candidates": [
                            {
                                "finishReason": "STOP",
                                "content": {
                                    "parts": [
                                        {"functionCall": dict(name=name, args={"seconds": 12})}
                                    ]
                                },
                            }
                        ]
                    },
                )
            self.assertTrue(data["stream"])
            self.assertEqual(data["messages"][-2], dict(role="assistant", content="回复"))
            if req.url.path.endswith("/messages"):
                name = data["tools"][0]["name"]
                return events(
                    dict(
                        type="content_block_delta",
                        index=0,
                        delta=dict(type="text_delta", text="好"),
                    ),
                    dict(
                        type="content_block_start",
                        index=1,
                        content_block=dict(type="tool_use", name=name, id="a", input={}),
                    ),
                    *[
                        dict(
                            type="content_block_delta",
                            index=1,
                            delta=dict(type="input_json_delta", partial_json=x),
                        )
                        for x in ('{"seconds":', "12}")
                    ],
                    dict(type="message_delta", delta={"stop_reason": "tool_use"}),
                    dict(type="message_stop"),
                )
            name = data["tools"][0]["function"]["name"]
            self.assertNotIn(".", name)
            return events(
                choice(
                    dict(
                        content="好",
                        tool_calls=[
                            dict(id="a", index=0, function=dict(name=name, arguments='{"sec'))
                        ],
                    )
                ),
                choice(
                    dict(tool_calls=[dict(index=0, function=dict(arguments='onds":12}'))]),
                    "tool_calls",
                ),
                {"choices": []},
            )

        for provider in ("openai", "claude", "gemini"):
            with self.subTest(provider=provider):
                model = await self.service(provider, respond)
                parts = [e async for e in model.stream(self.request)]
                self.assertEqual(parts[:-1], ["好"])
                reply = parts[-1]
                self.assertEqual(reply.text, "好")
                self.assertEqual(reply.calls[0].name, "ui.timer.start")
                self.assertEqual(reply.calls[0].arguments, dict(seconds=12))

    async def test_incomplete_stream_and_invalid_arguments_fail_closed(self):
        for response in [
            events(choice(dict(content="还没完成"))),
            events({"error": {"message": "secret"}}),
            events(
                choice(
                    dict(tool_calls=[dict(function=dict(name="unknown", arguments="{}"))]),
                    "tool_calls",
                )
            ),
            *[
                events(
                    choice(
                        dict(
                            tool_calls=[
                                dict(function=dict(name="f0_ui_timer_start", arguments=value))
                            ]
                        ),
                        "tool_calls",
                    )
                )
                for value in ("{", "{}", "[]", '{"seconds":"12"}')
            ],
            events(choice(dict(content="一半"), "length")),
        ]:
            model = await self.service("openai", lambda _, r=response: r)
            with self.assertRaises(ValueError) as failed:
                _ = [e async for e in model.stream(self.request)]
            self.assertNotIn("secret", str(failed.exception))

    async def test_multiple_non_streamed_tool_calls(self):
        def respond(req):
            fn = json.loads(req.content)["tools"][0]["function"]["name"]
            calls = [
                dict(id=str(i), function=dict(name=fn, arguments=json.dumps(dict(seconds=i))))
                for i in (1, 2)
            ]
            return httpx.Response(
                200,
                json={
                    "choices": [{"message": {"tool_calls": calls}, "finish_reason": "tool_calls"}]
                },
            )

        model = await self.service("openai", respond)
        reply = await model.complete(self.request)
        self.assertEqual([c.arguments["seconds"] for c in reply.calls], [1, 2])
        self.assertFalse(reply.text)
