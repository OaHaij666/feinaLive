from typing import Protocol
from urllib.parse import quote

from feina.config import Route
from feina.config.catalog import Preset


class Generator(Protocol):
    async def generate(self, prompt: str, system: str) -> str: ...


class TextRoute(Route):
    provider: str = "disabled"


PRESETS = {
    "disabled": Preset("未启用", "none", needs_key=False),
    "openai": Preset("OpenAI", "chat", "https://api.openai.com/v1", "gpt-4o-mini"),
    "deepseek": Preset("DeepSeek", "chat", "https://api.deepseek.com", "deepseek-chat"),
    "qwen": Preset(
        "通义千问", "chat", "https://dashscope.aliyuncs.com/compatible-mode/v1", "qwen-plus"
    ),
    "doubao": Preset(
        "火山方舟", "chat", "https://ark.cn-beijing.volces.com/api/v3", model_hint="填写接入点 ID"
    ),
    "kimi": Preset("Kimi", "chat", "https://api.moonshot.cn/v1", "moonshot-v1-8k"),
    "ollama": Preset("Ollama", "chat", "http://127.0.0.1:11434/v1", "qwen3", needs_key=False),
    "custom": Preset("OpenAI 兼容", "chat", "http://127.0.0.1:8000/v1", "local", needs_key=False),
    "claude": Preset("Anthropic", "messages", "https://api.anthropic.com/v1", "claude-sonnet-4-5"),
    "gemini": Preset(
        "Google Gemini",
        "gemini",
        "https://generativelanguage.googleapis.com/v1beta",
        "gemini-2.5-flash",
    ),
}


async def chat(client, r, key, prompt, system):
    messages = [{"role": "system", "content": system}] if system else []
    messages.append({"role": "user", "content": prompt})
    res = await client.post(
        r.url + "/chat/completions",
        headers={"Authorization": "Bearer " + key} if key else {},
        json={"model": r.model, "messages": messages},
    )
    return res.raise_for_status().json()["choices"][0]["message"]["content"]


async def messages(client, r, key, prompt, system):
    res = await client.post(
        r.url + "/messages",
        headers={"x-api-key": key, "anthropic-version": "2023-06-01"},
        json={
            "model": r.model,
            "system": system,
            "messages": [{"role": "user", "content": prompt}],
            "max_tokens": 1024,
        },
    )
    return "".join(
        part["text"] for part in res.raise_for_status().json()["content"] if part["type"] == "text"
    )


async def gemini(client, r, key, prompt, system):
    body = {"contents": [{"role": "user", "parts": [{"text": prompt}]}]}
    if system:
        body["systemInstruction"] = {"parts": [{"text": system}]}
    res = await client.post(
        f"{r.url}/models/{quote(r.model, safe='')}:generateContent",
        headers={"x-goog-api-key": key},
        json=body,
    )
    return "".join(
        part.get("text", "")
        for part in res.raise_for_status().json()["candidates"][0]["content"]["parts"]
        if not part.get("thought")
    )


PROTOCOLS = {"chat": chat, "messages": messages, "gemini": gemini}


class Generation:
    def __init__(self, client, route, catalog):
        self.client = client
        self.route = route
        self.catalog = catalog

    async def generate(self, prompt, system=""):
        r = self.route()
        if r.provider == "disabled":
            raise ValueError("请先选择文本模型")
        fn, key = self.catalog.resolve(r)
        answer = await fn(self.client, r, key, prompt, system)
        if not isinstance(answer, str) or not answer.strip():
            raise ValueError("服务未返回文本")
        return answer
