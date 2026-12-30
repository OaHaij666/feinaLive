from dataclasses import replace

from pydantic import Field

from feina.config import Route
from feina.config.catalog import Preset

from .features import Feature


class TextRoute(Route):
    disabled_features: list[Feature] = Field(default_factory=list, max_length=4)
    provider: str = "disabled"


def generation_model(value):
    model = value.rsplit("/", 1)[-1].lower()
    if model.startswith(
        (
            "text-embedding-",
            "gemini-embedding-",
            "nomic-embed-",
            "qwen3-embedding",
            "qwen3.7-text-embedding",
        )
    ):
        raise ValueError("请在向量模型配置中使用 Embedding 模型")


_OPTIONS = {
    "disabled": Preset("未启用", "none", needs_key=False),
    "openai": Preset("OpenAI", "chat", "https://api.openai.com/v1", "gpt-6-luna"),
    "deepseek": Preset("DeepSeek", "deepseek", "https://api.deepseek.com", "deepseek-flash"),
    "qwen": Preset(
        "通义千问", "chat", "https://dashscope.aliyuncs.com/compatible-mode/v1", "qwen-plus"
    ),
    "doubao": Preset(
        "火山方舟", "chat", "https://ark.cn-beijing.volces.com/api/v3", model_hint="填写接入点 ID"
    ),
    "kimi": Preset("Kimi", "chat", "https://api.moonshot.cn/v1", "moonshot-v1-8k"),
    "ollama": Preset("Ollama", "chat", "http://127.0.0.1:11434/v1", "qwen3", needs_key=False),
    "custom": Preset("OpenAI 兼容", "chat", "http://127.0.0.1:8000/v1", "local", needs_key=False),
    "claude": Preset("Anthropic", "messages", "https://api.anthropic.com/v1", "claude-sonnet-5-6"),
    "gemini": Preset(
        "Google Gemini",
        "gemini",
        "https://generativelanguage.googleapis.com/v1beta",
        "gemini-3.5-flash-lite",
    ),
}


CAPABILITIES = ("多轮文本", "流式输出", "工具提议", "图片", "结构化输出", "工具结果")
PRESETS = {
    name: replace(
        option,
        capabilities=(
            tuple(c for c in CAPABILITIES if c != "图片") if name == "deepseek" else CAPABILITIES
        )
        if option.url
        else (),
        features=(
            ("stream", "tools", "structured", "tool_results")
            if name == "deepseek"
            else ("stream", "tools", "vision", "structured", "tool_results")
        )
        if option.url
        else (),
    )
    for name, option in _OPTIONS.items()
}
