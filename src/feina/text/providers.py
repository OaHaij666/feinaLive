from dataclasses import replace

from pydantic import Field

from feina.config import Route
from feina.config.catalog import Preset

from .features import Feature


class TextRoute(Route):
    disabled_features: list[Feature] = Field(default_factory=list, max_length=4)
    provider: str = "disabled"


_OPTIONS = {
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


CAPABILITIES = ("多轮文本", "流式输出", "工具提议", "图片", "结构化输出", "工具结果")
PRESETS = {
    name: replace(
        option,
        capabilities=CAPABILITIES,
        features=("stream", "tools", "vision", "structured", "tool_results") if option.url else (),
    )
    for name, option in _OPTIONS.items()
}
