"""Trusted installation manifest. User data can select IDs, never Python paths."""

from dataclasses import dataclass

from feina.kernel import Plugin
from feina.plugins.base import Configuration, CredentialsPlugin, schemas_for
from feina.plugins.models import TextPlugin, VoicePlugin
from feina.plugins.production import (
    AvatarPlugin,
    BroadcastPlugin,
    LibraryPlugin,
    LipSync,
    LivePlugin,
    PlayoutPlugin,
    RehearsalLive,
    ScreensPlugin,
)
from feina.plugins.tools import AvatarTools, ComponentPlugin, MCPPlugin, SystemTools, ToolsPlugin
from feina.studio.runtime import Studio


@dataclass(frozen=True, slots=True)
class Feature:
    plugin: type[Plugin]
    title: str
    group: str
    description: str
    default_label: str = "内置实现"
    alternatives: tuple[tuple[str, str, type[Plugin]], ...] = ()

    def choices(self):
        return {
            "default": self.default_label,
            **{key: label for key, label, _ in self.alternatives},
        }

    def resolve(self, key):
        if key == "default":
            return self.plugin
        for name, _, plugin in self.alternatives:
            if name == key:
                return plugin
        raise ValueError("未知插件实现")

    def __post_init__(self):
        if len(self.choices()) != len(self.alternatives) + 1:
            raise ValueError("duplicate implementation")
        for _, _, plugin in self.alternatives:
            for attr in ("id", "requires", "provides", "sections"):
                if getattr(self.plugin, attr, None) != getattr(plugin, attr, None):
                    raise ValueError(f"incompatible implementation: {self.plugin.id}.{attr}")


FEATURES = (
    Feature(
        Configuration,
        "工作台配置",
        "工作台",
        "读取角色、布局和服务设置。停用后，依赖配置的服务将等待恢复。",
    ),
    Feature(
        CredentialsPlugin,
        "系统凭据",
        "工作台",
        "从系统凭据库读取模型密钥。停用不会删除已保存的密钥。",
    ),
    Feature(
        ScreensPlugin,
        "页面连接",
        "工作台",
        "管理主直播页与播放回执。停用会断开页面连接，管理接口仍可用。",
    ),
    Feature(
        LibraryPlugin, "本地曲库", "直播互动", "向直播组件提供本地曲目。停用后仍保留素材文件。"
    ),
    Feature(
        ToolsPlugin,
        "工具目录",
        "工具",
        "汇集工具并检查调用权限、参数、并发和超时。停用会撤下全部工具。",
    ),
    Feature(SystemTools, "系统工具", "工具", "提供读取本机时间的工具。"),
    Feature(
        ComponentPlugin, "组件工具", "工具", "接收主直播页上报的工具。恢复时重新登记仍在线的组件。"
    ),
    Feature(MCPPlugin, "MCP 连接", "工具", "连接已配置的 MCP 服务并发现工具。恢复时会重新连接。"),
    Feature(TextPlugin, "语言模型", "模型与播出", "生成回复与工具提议。停用后仍可手动输入台词。"),
    Feature(
        VoicePlugin,
        "语音合成",
        "模型与播出",
        "将台词合成为语音。停用会结束当前播报并清空等待队列。",
    ),
    Feature(
        LivePlugin,
        "直播接入",
        "直播互动",
        "接收弹幕与礼物。切换实现或停用会结束当前场次并清空该场次的播报。",
        "模拟房间、哔哩哔哩和抖音中继",
        (("rehearsal", "仅本地模拟房间", RehearsalLive),),
    ),
    Feature(AvatarPlugin, "数字人渲染", "数字人", "向独立画面输出表情和姿态。停用后语音仍可播放。"),
    Feature(AvatarTools, "表演工具", "数字人", "向工具目录提供临时动作、表情和复位操作。"),
    Feature(
        PlayoutPlugin,
        "语音播放",
        "模型与播出",
        "按直播页回执更新播放进度。停用会停止播放并清空队列。",
    ),
    Feature(LipSync, "口型同步", "数字人", "让数字人跟随实际播放电平开口。停用后保留画面和语音。"),
    Feature(
        BroadcastPlugin,
        "播报队列",
        "模型与播出",
        "编排合成、预加载和送播。停用会结束当前语句并清空队列。",
    ),
)
CATALOG = {entry.plugin.id: entry for entry in FEATURES}
BUILTINS = tuple(entry.plugin for entry in FEATURES)
SCHEMAS = schemas_for((Studio, *BUILTINS))
