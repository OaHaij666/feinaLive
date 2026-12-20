# FeinaLive 外围契约

本文档定义进入 Agent Core 之前已经稳定的外围接口。Agent Core 只能依赖这些契约，不应直接依赖具体平台、厂商、前端页面或数字人驱动。

## 契约版本

当前契约版本为 `0.1`。字段增加应保持向后兼容，字段删除或语义改变需要提升版本并同步更新测试。

## 依赖方向

```text
config
  ↑
live   text   voice   tools   playout   avatar
  ↑      ↑      ↑        ↑       ↑        ↑
             studio
               ↑
            gateway
               ↑
            hosting
```

业务域之间不互相导入。组合关系由 `studio` 负责，HTTP、WebSocket 和浏览器细节由 `gateway` 负责。

## 直播事件

`feina.live.Message` 是直播平台进入系统后的统一事件。

| 字段 | 类型 | 约束 | 说明 |
| --- | --- | --- | --- |
| `kind` | 枚举 | `chat`、`gift`、`follow`、`join`、`like` | 事件类型 |
| `user` | 字符串 | 1 至 64 字符 | 平台显示名 |
| `text` | 字符串 | 1 至 500 字符 | 弹幕文本或人类可读的事件描述 |
| `event_id` | 字符串 | 最多 128 字符 | 平台 ID，缺失时由会话生成 |

平台适配器负责完成协议解析、字段截断和事件类型归一化。Agent Core 不读取平台原始包，也不判断平台名称。

场次由 `feina.live.Room` 描述。场次切换会清理事件去重、历史事件、计数和当前播报输出。

## LLM

`feina.text.contracts.Request` 表示一次独立的模型请求。它包含消息、系统提示、图片、工具声明、结构化输出约束和显式工具结果。

`Generator.complete` 只返回一个 `Reply`。`Generator.stream` 返回文本增量，最后必须返回一个完整 `Reply`。调用方必须丢弃没有完成事件的流。

模型层只负责生成和解析，不执行工具。工具调用必须经过 `tools.Registry` 再次完成权限、并发、超时和参数校验。

### Provider 能力

Provider 通过配置中的 `disabled_features` 进行显式能力约束。当前能力名如下

- `stream`
- `tools`
- `vision`
- `structured`

服务端不会探测账户能力，也不会因为账号返回某种错误而修改配置。厂商协议差异保留在 `text` 域的适配器中。

## 语音

`feina.voice.Speech` 将服务配置绑定为一次合成任务。队列保存绑定后的路由，不保存凭据。凭据由配置保险库按合成时读取。

同步合成返回音频字节和媒体类型。流式合成返回带有音频块和可选时间标记的异步迭代器。

| 约束 | 值 |
| --- | --- |
| 单句音频上限 | 32 MiB |
| 时间标记上限 | 16000 |
| 并发合成上限 | 2 |
| 语音队列上限 | 20 条 |

TTS 适配器负责厂商请求格式、错误转换和音频格式判断。上层不依赖厂商的请求字段。

## 播放与数字人

`playout.Playback` 是声音输出的本地时钟。浏览器回传的播放进度决定数字人的口型电平和字幕进度。

`avatar.Cue` 表达语义动作。它只包含语义，不包含某个驱动的参数。

| 字段 | 说明 |
| --- | --- |
| `mood` | `neutral`、`happy`、`thinking`、`shy`、`confused`、`surprised` |
| `gesture` | `none`、`nod`、`shake`、`wink`、`tilt` |
| `duration` | 动作持续时间 |
| `intensity` | 动作强度 |

数字人驱动将 `Pose` 解释为具体的眉毛、眼睛、头部、身体和特殊动作。THA3、轻量立绘、Live2D 和 Spine 都应位于该解释层之后。

数字人端是只读输出端。它不提供业务控制接口，不保存 Agent 状态，也不读取直播平台事件。

## 工具

工具由 `feina.tools.Tool` 描述。

| 字段 | 说明 |
| --- | --- |
| `name` | 组内工具名 |
| `description` | 提供给模型和管理端的说明 |
| `schema` | JSON Schema 参数声明 |
| `run` | 异步执行函数 |

注册表为工具名添加组前缀。MCP 工具使用 `mcp.<连接名>` 组，前端组件使用自己的组件组，内置工具使用 `system` 或其他明确组名。

调用流程固定为发现、授权、校验、执行、记录。调用记录只保存名称、状态、耗时和时间，不保存参数、结果或服务端错误正文。

| 权限 | 行为 |
| --- | --- |
| `enabled` | 允许模型流程和管理端调用 |
| `manual` | 只允许管理端显式调用 |
| `disabled` | 拒绝调用 |

MCP 当前使用 Streamable HTTP。MCP 连接断开时移除该连接注册的工具，并按退避策略重连。

## 配置

配置分成以下边界

| 配置 | 所属职责 |
| --- | --- |
| `profile` | 主播角色和系统提示 |
| `text` | 文本模型路由和能力禁用项 |
| `voice` | TTS 路由、流式选项和音色收藏 |
| `avatar` | 数字人驱动和表现参数 |
| `tools` | 工具权限和并发策略 |
| `mcp` | MCP 连接地址 |
| `layout` | 已发布的直播页面布局 |
| `scenes` | 管理端保存的布局场景 |

普通配置进入本地 JSON 文件，密钥进入系统凭据存储。配置文件中不出现密钥。配置写入采用临时文件替换，条件更新使用完整快照比较。

## Agent Core 的接入面

Agent Core 以后只需要依赖以下能力

```text
LiveEventSource       读取统一直播事件
TextGenerator         生成文本和工具提议
SpeechSynthesizer     合成完整音频或音频流
ToolCatalog           查询可用工具
ToolExecutor          执行已授权工具
PerformanceSink       发送语义表现
PlaybackSink          请求播报并接收播放状态
Configuration         读取当前角色和运行配置
```

这些名称代表职责，具体 Python 类可以继续演进。Agent Core 不应依赖 `gateway`、FastAPI、浏览器 WebSocket、具体 Provider、MCP SDK 或 THA3。

## 当前明确不在契约内

- OBS 场景自动组装
- 真实云账户验证
- 真实直播间验证
- Agent Core 的循环和工作流
- Memory 的读写策略
- 自动情绪识别
- Live2D、Spine 和 Spout 的具体驱动
