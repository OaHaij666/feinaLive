"""Trusted installation manifest. User data can select IDs, never Python paths."""

from dataclasses import dataclass

from feina.kernel import Plugin
from feina.plugins.activities import ActivityPlugin
from feina.plugins.agent import DefaultLoopPlugin, HarnessPlugin
from feina.plugins.agent_text import TextModelPlugin
from feina.plugins.avatar import PerformancePlugin, PortraitOutputPlugin, PuppetDriver, THADriver
from feina.plugins.base import Configuration, CredentialsPlugin, schemas_for
from feina.plugins.cognition import ActionPlugin, AttentionPlugin, PerceptionPlugin, ReflexPlugin
from feina.plugins.memory import MemoryPlugin
from feina.plugins.models import EmbeddingPlugin, TextPlugin, VoicePlugin
from feina.plugins.production import (
    AvatarPlugin,
    BilibiliPlatform,
    BroadcastPlugin,
    DouyinPlatform,
    LayoutUpdates,
    LibraryPlugin,
    LipSync,
    LivePlugin,
    PlayoutPlugin,
    RehearsalLive,
    ScreensPlugin,
    SimulatedPlatform,
)
from feina.plugins.scene import (
    ExpressionPlugin,
    GameActivityPlugin,
    HostActivityPlugin,
    SceneAgentPlugin,
    SceneBroadcastPlugin,
    SceneLivePlugin,
    SceneMemoryPlugin,
    ScenePlugin,
)
from feina.plugins.streamer import (
    EpisodesPlugin,
    FocusPlugin,
    MindPlugin,
    ReflectionPlugin,
    RelationsPlugin,
    SocialPlugin,
    StreamerPlugin,
    WorkerPlugin,
    WorldNotesPlugin,
)
from feina.plugins.tools import AvatarTools, ComponentPlugin, MCPPlugin, SystemTools, ToolsPlugin
from feina.plugins.video import DesktopCapturePlugin, GameVideoPlugin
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
    Feature(ReflectionPlugin, "近期复盘", "智能体", "基于有记录的重复结果给意图角色提供复查建议。"),
    Feature(WorldNotesPlugin, "存档地图", "智能体", "按指定存档记住观察到的路线，不保存当前库存。"),
    Feature(
        StreamerPlugin, "多智能体直播", "直播互动", "组装本场活动、通信与委托，记录行动和播出回执。"
    ),
    Feature(MindPlugin, "Mind · 意图", "智能体", "决定当前方向，处理提案、履约与复查。"),
    Feature(SocialPlugin, "Social · 交流", "智能体", "选择话题、回应弹幕和送播。"),
    Feature(FocusPlugin, "Focus · 游戏", "智能体", "在授权范围内观察环境、推进游戏、核验结果。"),
    Feature(WorkerPlugin, "Task · 后台委托", "智能体", "按需创建只读工作者，独立调查和汇报。"),
    Feature(EpisodesPlugin, "跨场经历", "智能体", "将活动结果按角色保留，最长 30 天。"),
    Feature(
        RelationsPlugin,
        "观众称呼",
        "智能体",
        "开播时另行选择是否按稳定身份保留观众主动提供的称呼。",
    ),
    Feature(
        MemoryPlugin, "角色笔记", "智能体", "保存可编辑的角色笔记，不自动把模型内容写入长期记忆。"
    ),
    Feature(ActivityPlugin, "活动调度", "智能体", "管理主播、游戏和其他活动的启停、暂停与切换。"),
    Feature(ActionPlugin, "行动仲裁", "智能体", "按资源协调活动与反射动作，未知结果需要人工确认。"),
    Feature(ReflexPlugin, "即时反射", "智能体", "在模型思考前执行高优先级反应并管理冷却。"),
    Feature(AttentionPlugin, "注意力路由", "智能体", "按重要程度分配消息，过滤重复或过期的信息。"),
    Feature(PerceptionPlugin, "感知管线", "智能体", "统一接收外部信号，先反射再决定是否唤醒活动。"),
    Feature(
        TextModelPlugin,
        "Agent 文本适配",
        "智能体",
        "把通用 Agent 决策连接到当前语言模型与工具目录。",
    ),
    Feature(
        DefaultLoopPlugin, "Agent 默认循环", "智能体", "调用模型、执行工具并在同一会话中继续推理。"
    ),
    Feature(HarnessPlugin, "Agent 会话", "智能体", "为活动提供可替换的通用 Agent Harness。"),
    Feature(ScenePlugin, "主播场景导演", "直播互动", "组合主播与游戏活动，处理战报、弹幕和表现。"),
    Feature(
        HostActivityPlugin, "主播活动", "智能体", "根据直播动态与战报决定是否发言，停用会结束本场。"
    ),
    Feature(
        GameActivityPlugin,
        "游戏活动",
        "智能体",
        "独立游戏目标、会话与工具范围，停用后主播仍能互动。",
    ),
    Feature(
        ExpressionPlugin,
        "表情反射",
        "数字人",
        "收到礼物或关键战报后直接表现情绪，受表演工具权限控制。",
    ),
    Feature(
        SceneLivePlugin,
        "活动互动接入",
        "直播互动",
        "将当前直播间接收的弹幕、关注与礼物送入感知系统。",
    ),
    Feature(
        SceneMemoryPlugin,
        "角色笔记接入",
        "智能体",
        "读取当前角色的本地笔记，停用后新请求不再附加笔记。",
    ),
    Feature(SceneAgentPlugin, "场景模型桥", "智能体", "将场景活动连接到可替换 Agent Harness。"),
    Feature(
        SceneBroadcastPlugin, "场景播出桥", "模型与播出", "将场景产生的台词连接到当前播报队列。"
    ),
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
    Feature(LayoutUpdates, "布局更新", "工作台", "将已保存布局同步给在线页面。"),
    Feature(
        LibraryPlugin, "本地曲库", "直播互动", "向直播组件提供本地曲目。停用后仍保留素材文件。"
    ),
    Feature(
        GameVideoPlugin, "游戏画面源", "直播互动", "将本机采集的实时画面提供给工作台和直播页。"
    ),
    Feature(DesktopCapturePlugin, "本机窗口采集", "直播互动", "提供浏览器窗口画面来源。"),
    Feature(PerformancePlugin, "数字人表演输入", "数字人", "汇合表情、动作与语音口型。"),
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
    Feature(EmbeddingPlugin, "向量模型", "模型与播出", "为扩展提供独立的文本向量生成服务。"),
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
    Feature(SimulatedPlatform, "模拟直播间", "直播互动", "本地排练及人工注入事件。"),
    Feature(BilibiliPlatform, "哔哩哔哩直播", "直播互动", "主动连接哔哩哔哩弹幕服务。"),
    Feature(DouyinPlatform, "抖音直播中继", "直播互动", "接收本机授权中继的事件与心跳。"),
    Feature(AvatarPlugin, "数字人渲染", "数字人", "向独立画面输出表情和姿态。停用后语音仍可播放。"),
    Feature(PuppetDriver, "轻量立绘驱动", "数字人", "在浏览器中把表演姿态绘制为立绘。"),
    Feature(THADriver, "THA3 渲染驱动", "数字人", "使用本地模型计算画面。"),
    Feature(
        PortraitOutputPlugin,
        "数字人画面输出",
        "数字人",
        "提供独立数字人网页及直播场景中的挂载画面。",
    ),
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
