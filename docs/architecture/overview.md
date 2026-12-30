# 系统架构

[文档索引](../README.md) · [内核设计](kernel.md) · [迁移计划](../plugin-migration.md)

## 现在怎样播出

运行 `run.py` 时，[宿主](../../src/feina/hosting/server.py) 绑定三个本机端口。[assemble](../../src/feina/hosting/build.py) 为这次运行创建一个 Kernel，并加载环境、内置能力和网关。三个 ASGI 应用共享一个 [Studio 视图](../../src/feina/studio/runtime.py)，每次操作读取当前可用的服务。每个页面只开放本角色的接口。

```mermaid
flowchart LR
    Control[管理端 9280] -->|配置、手动指令| Studio[Studio]
    Live[直播平台] -->|统一事件| Studio
    Studio -->|请求与提议| Text[文本模型]
    Studio -->|校验与执行| Tools[工具注册表]
    Tools --> MCP[MCP 连接]
    Studio -->|文本| Voice[语音合成]
    Voice -->|音频| Broadcast[播出协调]
    Broadcast -->|播放指令| Overlay[叠加层 9281]
    Studio -->|事件与布局| Overlay
    Tools <-->|组件调用与回包| Overlay
    Overlay -->|实际播放进度| Playback[Playback]
    Playback -->|口型电平| Avatar[表演与渲染]
    Avatar --> Portrait[透明数字人 9282]
    Overlay --> OBS[OBS 手动合成]
    Portrait --> OBS
    Game[游戏画面] --> OBS
```

**切场与断线**　场次标识隔离事件，主直播页拥有播放权和组件工具。切换场次会终止播报，旧播放器的回执不能推进下一句。管理端试听不进入直播队列。

**组件自治**　组件可以完全在浏览器本地运行，也可以订阅直播事件或声明工具。点歌队列属于前端组件。管理操作走工作台，不通过管理员弹幕触发。

## 代码依赖

```mermaid
flowchart TD
    App[应用装配与配置] -->|选择实现| Plugins[内置插件]
    App -->|管理实例| K[Kernel]
    Plugins -->|声明依赖| Contracts[领域服务契约和数据类型]
    Plugins -->|申请资源作用域| K
```

箭头表示代码依赖。Kernel 无业务导入，契约不引用具体插件。装配层决定启用哪些实现，业务对象的内部算法仍属于领域模块。只有需要独立启停、替换或贡献能力的边界才成为插件。

| 层次 | 决定什么 | 例子 |
| --- | --- | --- |
| Kernel | 服务何时可见，依赖何时满足，退出由谁清理 | 一个插件实例的任务和清理回调 |
| 公共契约 | 输入、输出、生命周期和错误的业务含义 | 统一直播消息、工具描述、播放回执 |
| 插件 | 具体实现与资源归属 | MCP 连接管理、模型路由、运行循环、游戏扩展 |
| 应用装配 | 实现选择、配置、启动和对外呈现 | 游戏直播预设、本机工作台 |

**三种通信方式**　需要结果时调用有类型的服务。已发生的事实适合发布事件。允许干预的流程才开放有顺序的 Hook。手动调用工具先经过 Guard，成功后发送 `ToolExecuted`，见[工作台示例](../plugin-development/studio.md)。

## 工作台如何管理插件

[安装清单](../../src/feina/hosting/catalog.py)列出受信任的实现和可切换选项。[宿主管理服务](../../src/feina/hosting/management.py)读取独立的 `plugins.json`，按选择登记定义。`enabled=False` 的定义从未执行初始化。模型和直播业务只依赖各自的契约。

[管理端路由](../../src/feina/gateway/plugins.py)通过[管理契约](../../src/feina/contracts/management.py)读取快照并提交带版本的操作。网关向管理页面提供名称、依赖、状态和故障类型，页面不接触 Kernel 或插件对象。只有宿主可以停用运行环境与网关。详见 [ADR 005](../decisions/005-plugin-management.md)。

## 运行时的必要依赖

下面的箭头从服务提供者指向消费者。上游停用时，下游等待。网关按请求查找可选服务，停用语音时仍能操作场次和模型。

```mermaid
flowchart TD
    env[environment] --> config[configuration]
    env --> cred[credentials]
    env --> library[library]
    env --> gateway[gateway]
    env --> avatar[avatar]
    config --> avatar
    config --> tools[tools]
    config --> mcp[mcp]
    config --> text[text]
    config --> voice[voice]
    config --> broadcast[broadcast]
    cred --> text
    cred --> voice
    tools --> mcp
    tools --> system[system-tools]
    tools --> components[component-tools]
    tools --> expressions[avatar-tools]
    avatar --> expressions
    avatar --> sync[lip-sync]
    screens[screens] --> components
    screens --> live[live]
    screens --> output[playout]
    screens --> broadcast
    output --> sync
    output --> broadcast
    voice --> broadcast
    tools --> actions --> reflexes --> perception
    activities --> attention --> perception
    perception --> scene
    activities --> scene
    tools --> scene
    actions --> scene
    config --> scene
    screens --> scene
    config --> memory --> notes[scene-memory]
    scene --> notes
    tools --> adapt[agent-text]
    text --> adapt --> loop[agent-loop]
    tools --> loop --> harness[agent-harness]
    harness --> bridge[scene-agent]
    loop --> bridge
    adapt --> bridge
    scene --> bridge
    scene --> host[host-activity]
    scene --> game[game-activity]
    scene --> reactions
    live --> input[scene-live]
    scene --> input
    scene --> speech[scene-broadcast]
    broadcast --> speech
```

例如停用 `avatar` 时，`avatar-tools` 撤回表演工具，`lip-sync` 解除口型回调，播放器和队列继续工作。恢复后会按当前电平重新绑定。停用 `voice` 时，`broadcast` 会停止当前语句并清空队列，恢复后需要重新提交。详细归属见[工作台插件实操](../plugin-development/studio.md)与[决策记录](../decisions/004-studio-activation.md)。

## 模型接入

文本生成 `Generator`、语音合成 `Synthesizer` 与向量生成 `Embedder` 通过各自的插件注册。配置层复用地址校验、按服务区分的凭据和服务商预设，协议适配器负责各自的请求、响应与能力边界。设计参考 [LiteLLM 的协议转换接口](https://github.com/BerriAI/litellm/blob/main/litellm/llms/base_llm/chat/transformation.py)和 [AI SDK 的独立模型接口](https://ai-sdk.dev/providers/community-providers/custom-providers)。

DeepSeek 的思考数据只在同模型路由的同轮工具调用中由 Agent 回传。公开生成接口不返回思考数据，手动反馈工具结果时使用非思考模式。见 [DeepSeek 思考模式](https://api-docs.deepseek.com/guides/thinking_mode/)。

语音队列以语句为单位绑定路由，取消时关闭关联的流，并在原生合成退出后释放 Windows 系统音色的并发名额。语句生命周期参考 [Pipecat 的 TTS 音频上下文](https://github.com/pipecat-ai/pipecat/blob/main/src/pipecat/services/tts_service.py)。

向量插件负责按协议请求、校验和排序。通义千问 `text-embedding-v4` 适配器最多向上游每批发送 10 条文本。存储、索引和召回由调用方决定。见 [百炼 OpenAI 兼容向量接口](https://www.alibabacloud.com/help/en/model-studio/embedding-interfaces-compatible-with-openai)。

## 已装配的活动与认知

工作台默认使用[四类 Agent 场景](streamer/implementation.md)。`streamer` 注册场景、信箱和活动工厂目录。角色插件贡献 Mind、Social、Focus 和 Task 工厂。每场重新建立实例地址、预算与上下文。辅助记忆插件各自启停。通信方式与完整图示见[智能体架构](streamer/README.md)。

### 经典双活动预设

通用 [Agent Harness](../plugin-development/agent.md) 可以独立装配，默认循环通过契约调用模型和工具。默认循环允许替换，LangGraph 只属于具体循环实现。活动负责自己的节奏和上下文，主播与游戏由场景导演组合。感知先经过反射，再由注意力决定是否唤醒活动。行动仲裁按资源协调可安全抢占的动作，外部动作超时后锁住资源等待确认。Memory 只保存用户明确写入的角色笔记。每个 Agent 会话在内存中保留有界历史。

### 经典场景数据流

```mermaid
flowchart TB
    World[直播与游戏信号] --> Perception[Perception 感知]
    Perception --> Reflex[Reflex 即时反射]
    Reflex -->|未抑制| Attention[Attention 注意力]
    Reflex --> Action[Action 行动仲裁]
    Attention --> Host[主播 Activity]
    Attention --> Game[游戏 Activity]
    Host <--> Game
    Host --> Speech[表达与播出]
    Game --> Report[战报]
    Report --> Perception
    Game --> Action
    Action --> Tools[MCP / Tools]
    Memory[角色笔记] --> Host
    Game -->|定时或等待输入| Game
```

主播活动负责表达、互动、建议和授权范围内的活动控制。游戏活动只负责推进当前游戏并报告已确认事实。两者不会共享完整的模型上下文。OBS 仍由用户手动组合三个输出端口。
