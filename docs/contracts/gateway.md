# HTTP 与 WebSocket

[领域契约](domains.md) · [工作台运行手册](../runtime.md)

接口属于当前工作台。`/api/` 只在管理端注册。叠加层单独提供 `GET /audio/{token}` 和 `GET /tracks/{key}`，数字人只输出画面。默认回环地址和端口见[首页](../../README.md)。

## 管理端

| 路由 | 语义 |
| --- | --- |
| `GET /api/state` | 端口、场次、播放、队列、形象、MCP、工具、执行记录和曲库。`live_connection` 单独描述连接退场 |
| `GET /api/settings` | 公开配置、音色、预设及 `application` 生效状态，凭据只返回是否存在 |
| `PUT /api/settings/{key}` | 保存一个配置分区。运行期应用失败或超过等待期限时返回 503，并在 `application` 中返回 `saved_revision`、已确认的 `applied_revision` 和 `last_applied_revision`。无法确认当前生效版本时 `applied_revision` 为 `null` |
| `PATCH /api/settings/{key}` | 对 `layout`、`scenes`、`tools` 提交完整的 `expected` 和 `value`，冲突返回 409 及 `current` |
| `POST /api/room` | 用 `platform` 与 `room` 创建场次，取得 `id` |
| `DELETE /api/room/{sid}` | 仅关闭匹配的场次 |
| `POST /api/room/{sid}/heartbeat` 与 `DELETE /api/room/{sid}/heartbeat` | 本机中继续期或报告断开 |
| `POST /api/room/{sid}/events` | 以统一消息格式提交模拟事件或已授权的本机抖音中继事件，返回 `accepted` |
| `POST /api/preview` | 试听文本，返回音频和 `X-Audio-Bytes`。可解析的 WAV 另返回时长、采样率和声道信息 |
| `POST /api/say`、`POST /api/queue` | `text` 长度 1 至 800，`mood` 可选。立即送播或入队，后者返回 202 和语句 `id` |
| `DELETE /api/queue/{id}` | 移除待播项 |
| `POST /api/control` | `action` 为 `pause`、`resume`、`stop` 或 `volume`，音量取 0 至 1 |
| `POST /api/perform` | 与 `avatar.perform` 使用相同的 `Cue` |
| `POST /api/invoke/{name}` | 显式调用，参数放入 `arguments` 对象 |
| `POST /api/tracks`、`DELETE /api/tracks/{key}` | 使用 multipart `file` 上传有权使用的 WAV 或 MP3，或按键移除 |

通过 `GET /api/state` 的 `live_platforms` 发现可选平台、接入方式和默认房间。内置 `simulated`、`bilibili` 和 `douyin` 各由独立插件注册。B 站使用数字房间号。抖音采集由外部中继负责。中继可每 10 秒续期，或通过有效事件续期，30 秒无活动显示断开。以下事件可提交给模拟场次，重复提交相同标识可检查去重。

```json
{"kind":"gift","user":"夏日汽水","text":"星星 × 3","event_id":"gift-123"}
```

## 智能活动接口

下列接口只注册在控制端。`GET /api/state` 的 `scene` 字段也提供活动快照。管理页用启动时返回的 `run` 约束后续操作，避免旧窗口误停新场次。活动结束即释放会话，重新打开管理页不会自动开播。

| 路由 | 请求与结果 |
| --- | --- |
| `GET /api/activities` | 场次、角色状态、轮数、最近 80 条台词与战报、可用工具和锁定资源。导演不可用时返回 503 |
| `POST /api/activities/start` | [Options](../../src/feina/studio/roles.py) 定义 `mode`、`game`、`speak`、`goal`、`host_tools`、`game_tools`、`host_model`、`game_model`、`turns`、`idle_seconds` 和 `game_seconds`。默认 `rehearsal`，仅在 `model` 下接受工具授权 |
| `POST /api/activities/control` | 传 `run`、`target`（经典场景用 `host` 或 `game`，多智能体用 `mind`、`social` 或 `focus`）及 `action`（`start`、`pause`、`resume` 或 `stop`） |
| `POST /api/activities/message` | 传 `run`、`target` 和最多 500 字的 `text`，送入对应活动 |
| `POST /api/activities/stop` | 传 `run`，结束整场并返回空闲快照 |
| `POST /api/activities/team` | 多智能体场次命令，带 `op`、`run` 与对应参数，同步返回场次快照 |
| `GET /api/activities/records?run=…&offset=0` | 本场角色的记忆，返回 `memories` 与 `more_records`，每次最多 20 条 |
| `POST /api/activities/confirm` | 传已人工核对的 `resource`，解除结果未知锁，调用方自行决定是否继续 |
| `GET /api/activities/memory` | 返回当前 `character` 和 `notes` |
| `POST /api/activities/memory` | 传 `character`、旧值 `expected` 和新值 `notes`。角色或旧值不符时拒绝，空串删除 |

例如向 `/api/activities/start` 提交 `{"mode":"rehearsal","game":true}` 即可离线演示。输入、模型工具回包和会话记录不作为公开字幕广播。表达插件会发布表演动作，主播最终输出可能包含输入的内容。

### 多智能体场次

`POST /api/activities/start` 传 `{"preset":"streamer","mode":"rehearsal","game":true,"continuous":true,"turns":3000}`。`streamer` 字段列出已安装工厂、记忆插件和只读工具。`team` 包含本场目标版本、候选目标、运行实例、任务、用量、消息轨迹、播出状态、世界快照、约定、记忆首页和互动计数。没有活动时 `team` 为空。省略 `preset` 时采用 `classic`。

`POST /api/activities/team` 每次必须带当前 `run`。管理端刷新后再使用返回的版本，旧版本、无效问题和过期场次会被拒绝。

| `op` | 参数和行为 |
| --- | --- |
| `propose` | `text` 和当前目标 `revision`，由 Mind 和可选 Focus 评估 |
| `delegate` | `text`、可选 `key`、`target`（默认 `social`）、`kind`（默认 `research`，另有 `route.compare` 与 `inquiry`）。相同发起实例和键去重 |
| `update`、`cancel`、`answer` | 委托 `id` 和 `revision`。修改和回答需要 `text`，回答另带 `question_id` |
| `edit`、`delete`、`forget` | 记忆 `id`。修改带 `text`，`forget` 按观众主体删除称呼 |
| `fulfilled`、`explain`、`cancelled` | 公开约定的 `id` 与 `revision` |

## 插件管理接口

仅管理端提供以下接口。直播页和数字人页面不能发起管理操作。`GET /api/state` 的 `platforms` 列出可连接的平台，直播接入停用时为空。

| 路由 | 语义 |
| --- | --- |
| `GET /api/plugins` | 返回 `revision`、`items`、插件文件故障 `issue` 和业务配置修复建议 `repair` |
| `PUT /api/plugins/{id}` | 提交当前 `revision`、布尔值 `enabled` 与可选实现键 `implementation`。已选启用且启动失败时，再次提交启用可重试 |
| `POST /api/plugins/restore` | 提交 `revision`，仅在插件文件异常时备份并恢复默认选择 |
| `POST /api/plugins/repair-settings` | 提交 `revision`，仅在配置校验失败时备份并重置异常分区。`repair.sections` 为 `null` 表示原文件整体无法解析 |

`items` 的每项含 `id`、`title`、`group`、`description`、`enabled`、`protected`、`implementation`、`choices`、`state`、`error`、`blocked`、`provides`、`dependencies`、`dependents`、`missing` 和 `affected`。后四项分别为直接上游、直接下游、不可用上游和停用时会受影响的运行中下游。`enabled` 记录启动偏好，`state` 记录实际状态。插件启动或释放失败时，返回的最新快照中会出现 `failed`，调用方应检查 `blocked` 和 `error`。

写入成功返回新快照。受保护插件返回 `403`，未知插件返回 `404`，版本冲突、文件变化或清理锁定返回 `409`，格式或实现键错误返回 `422`，文件不可写返回 `503`。客户端遇到冲突应重新读取并确认操作，禁止自动重放。调用示例见[宿主决策记录](../decisions/005-plugin-management.md)。

## 服务停用与超时

- 缺少本次操作所需的服务时返回 `503`。`GET /api/state` 仍可读取可用服务的状态，离线工具返回空目录。网关本身停用期间，宿主保留端口，HTTP 返回 `503`，已建立的 WebSocket 用 `1012` 关闭。
- 工具 Guard 明确否决时返回 `403`，调用规则和参数不满足时仍返回 `422`。工具或模型请求超时返回 `504`，上游结果未知。已发出响应头的模型流通过末行 `error` 报告失败。
- 主直播页保持连接时，工作台保留它最后一次有效的组件声明，工具插件恢复后重新注册。窗口断开立即丢弃声明，下一任主窗口自行上报。只有旧调用的回包能完成对应请求。

## 模型排练

[生成接口](../../src/feina/gateway/generation.py) 共用一套输入。`POST /api/generate` 返回完整 JSON。`POST /api/generate/stream` 返回逐行 JSON，`delta` 为临时文本，只有 `done: true` 表示完成。消费方收到 `error` 或提前断流时，丢弃未完成提议。

```json
{
  "text": "距离开播还有多久？",
  "history": [{"role":"user","text":"今晚八点开播。"}],
  "tools": ["system.time"]
}
```

- `text` 最多 5000 字，`history` 最多 16 条，`tools` 和 `results` 分别最多 32 项。`target` 可选，用 `provider`、`url`、`model` 校验发送目标仍与已保存配置一致。
- `picture` 包含 `mime` 和 Base64 `data`，支持 PNG、JPEG、WebP，上限 4 MiB 和 1600 万像素。`output_schema` 为内联对象结构。
- 反馈同一次提议时重发原问题和原工具列表。为每个 `calls` 对象保留 `id`、`name`、`arguments` 和可选 `signature`，补入 `result` 字符串后放进 `results`。这是调用方提供的数据，不能据此确认工具已执行。

## 文本向量

`GET /api/settings` 在 `current.embedding` 和 `presets.embedding` 提供公开配置。用 `PUT /api/settings/embedding` 保存 `provider`、`url`、`model`、可选 `dimensions` 和可选 `secret`。省略 `secret` 可保留同服务商、同地址下的已存密钥。

`POST /api/embeddings` 接受 `{"texts":["第一段","第二段"]}`。一次接受 1 至 64 条非空文本，每条最多 16000 字符，总计最多 100000 字符。远端模型仍可能有更低的输入限制。请求通过已保存的向量路由执行，响应格式如下。

```json
{"space":"<route>:<model>:2","dimensions":2,"vectors":[[0.1,0.2],[0.3,0.4]]}
```

向量顺序与输入一致。响应成功时每条向量的维度一致，数值均有限。调用方可用 `space` 按服务商、地址、模型与维度隔离索引。如果兼容网关在同一模型 ID 下替换权重，需要另行区分索引或重建。服务会拒绝整批返回的数据不完整或校验失败的请求。

## 页面连接与组件

三个端口均使用 `/stream`。工作台与叠加层以 `type` 和 `body` 传递 `init`、`session`、`event`、`layout`、`tracks`、`playback`、`line` 和 `mirror`。`line` 携带字幕 `text`，空字符串清屏。多智能体字幕另带 `id` 和 `epoch`。主叠加层展示完最后一段后用 `caption` 回传这两个字段，过期或非主窗口回执无效。实际播放字幕优先。等待队列 `queue` 限管理端查看，文字截取前 64 字。

只有主叠加层处理 `play`、`pause`、`resume`、`stop`、`invoke` 并提交 `progress`、`tools`、`result`、`mirror`。播放回执含 `id`、`sequence`、`phase`、`position`、`level` 和可选 `duration`。注册组件工具时一次提交完整列表，最多 128 个。数字人连接只读。`mount` 消息指定驱动模块，驱动在 `web/shared/avatar/` 下导出 `mount(canvas)`，返回 `frame(packet)` 和 `close()`。JSON 帧通过 `frame` 消息携带缩放和驱动数据，二进制帧携带缩放百分比首字节和驱动数据。切换驱动或重连时重新挂载。服务端插件通过 `Drivers.register` 同时提供浏览器模块和将 `Pose` 解释为帧的工厂。

工作台通过 `GET /api/state` 的 `game_sources` 和 `capture_sources` 发现画面源。内置 `desktop` 由窗口采集插件注册。浏览器采集使用工作台的 `/capture/{source}` 发送 JPEG 帧，每个源同一时间只有一个发布者。工作台与直播页各通过自身端口的 `/game/{source}` 订阅最新帧和断线状态。来源停用时撤销发布和订阅，恢复后重新连接。组件用 `source` 选择画面源，空值保留留白。

[布局模型](../../src/feina/studio/schema.py) 用 `kind` 与 `instance` 标识组件，副本名为 `kind_编号`。`items: null` 表示默认布局，空列表隐藏全部。命名场景上限 24，组件实例编号 1 至 64。新增组件时在 [widgets.js](../../web/shared/widgets.js) 定义预设和绘制，需要本地行为时在 [components.js](../../web/overlay/components.js) 注册工厂。工具注册可选，组件不要读取管理端 API。
