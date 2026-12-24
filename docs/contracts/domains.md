# 领域契约

[文档索引](../README.md) · [传输协议](gateway.md) · [系统架构](../architecture/overview.md)

这里记录运行中工作台的契约 v0.1。类型暂时由各领域维护，移交插件前用测试固定行为。新增字段要有兼容默认值，删除字段或改变含义时同步更新版本、调用方和用例。

## 直播输入

[Connector](../../src/feina/live/protocols.py) 接收房间号、消息回调和连接状态回调。它负责把各平台数据转换为 [Message](../../src/feina/live/__init__.py)。场次管理器负责连接任务、重试和去重。平台凭据与原始包留在适配器内。

| 字段 | 约束 |
| --- | --- |
| `kind` | `chat`、`gift`、`join`、`follow`、`like`，默认 `chat` |
| `user` | 1 至 64 个字符 |
| `text` | 1 至 500 个字符，礼物等事件填写可读描述 |
| `event_id` | 最多 128 个字符，省略时生成新标识 |

每场保留最近 4096 个去重标识和 60 条历史事件。回调必须匹配活动场次。广播时事件带 `id`、`session`。切场清空历史、去重和统计，工作台再停止播报、复位表现和镜像状态。

## 文本生成

[Request 和 Reply](../../src/feina/text/contracts.py) 表示一次显式提交。调用方提供历史、系统指令、工具声明和可选的图片、结构约束、工具结果。消息以用户输入结束，函数名和工具结果标识分别唯一。请求内工具别名在响应时还原。调用方保管多轮历史。

`Generator.complete` 返回 `Reply`。`stream` 依次产生文本增量和完整 `Reply`。仅完整回复可提交 `calls` 或 `structured`。中途出错或取消时丢弃未完成的结果。模型适配器仅产生提议，执行另走工具注册表。接入协议和预设分开维护，当前包含 Chat Completions 兼容、Anthropic Messages 和 Gemini。`disabled_features` 可逐项关闭 `stream`、`tools`、`vision`、`structured`。

## 工具

[Registry](../../src/feina/tools/__init__.py) 按组替换工具。`Tool` 由组内 `name`、`description`、对象类型的 JSON Schema `schema` 和异步函数 `run` 组成。替换前验证整组，组内不允许重名。内置工具如 `system.time`，组件工具如 `ui.timer_2.start`，MCP 工具如 `mcp.game.echo`。

- [执行策略](../../src/feina/tools/policy.py) 在调用时检查权限、参数、并发与超时。`enabled` 为默认，`manual` 限管理端显式调用，`disabled` 拒绝。默认总并发 8，单工具并发 1，超时 20 秒。过载立即拒绝。最近 100 条记录仅保存名称、状态、耗时和时间。
- [MCP](../../src/feina/tools/mcp.py) 使用 Streamable HTTP，连接期间刷新工具。断开撤销对应分组，失败等待后重连。`Connections.close` 负责取消连接任务。改变工具目录不会撤销已发送的外部动作。
- [组件桥接](../../src/feina/tools/components.py) 将调用交给主直播页，按调用标识匹配回包。失去主窗口就撤销 `ui` 目录并结束未完成调用。

### 插件装配中的工具扩展点

[工具契约](../../src/feina/contracts/tools.py) 在独立装配测试中使用。`BeforeToolExecution` 是 `Guard(ToolRequest)`，只接收工具名和调用方确定的 `manual`。Guard 放行后仍要进入 `Registry.invoke`，重新检查权限、参数、并发和超时。成功返回后才发出 `ToolExecuted(name)`，其中不含参数或结果。失败与拒绝不会伪装成成功事件。

`AuditPlugin` 和 `PolicyPlugin` 是[集成测试插件](../../tests/test_kernel_mcp.py)，不改变当前工作台的执行路径。内核不会自动拦截任意工具调用。

## 合成、播放和表演

1. [Speech.bind](../../src/feina/voice/__init__.py) 保存提交时的路由和音色，开始合成时读取凭据。完整音频返回字节和 MIME，流式合成提供块和可选时间标记。单句最多 32 MiB、16000 个时间标记，同时最多两个合成任务。支持本地 SAPI、校准音及 OpenAI 兼容、Azure、ElevenLabs、MiniMax、豆包 V3 和通义千问等适配器。
2. [Broadcast](../../src/feina/studio/broadcast.py) 以语句 ID 关联入队和播放。队列上限 20，合成限时 80 秒，失败跳过并提示。暂停时不推进，停止时撤销预备项和当前任务。迟到的结果不能覆盖新任务。
3. [Playback](../../src/feina/playout/__init__.py) 只接受当前语句、递增序号和未明显倒退的位置。播放中使用语音轨电平，暂停或回执中断时闭口。非暂停状态回执消失超过 15 秒按失败处理。优先用时间标记分页字幕，缺少标记时按时长近似。
4. [Performance](../../src/feina/avatar/__init__.py) 接收语义 `Cue`，结合口型、眨眼和时间采样出 `Pose`。驱动解释姿态。`mood` 取 `neutral`、`happy`、`thinking`、`shy`、`confused`、`surprised`，`gesture` 取 `none`、`nod`、`shake`、`wink`、`tilt`。持续时间 0.4 至 20 秒，强度 0.1 至 1。现有驱动为轻量立绘和 THA3。Live2D、Spine 仅为扩展方向。

## 配置归属

[Store](../../src/feina/config/__init__.py) 管理普通 JSON 和条件替换，`Vault` 管理密钥。`profile` 管角色和提示词，`text`、`voice` 管路由，`avatar` 管驱动与形象，`tools` 管权限，`mcp` 管连接，`scenes` 保存命名布局，`layout` 为已发布快照。新提供商需声明能力、实现协议并提供离线样例。厂商错误在适配器内转换，日志省略密钥及原始请求和结果。
