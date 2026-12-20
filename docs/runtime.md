# 运行时边界

架构图标注的是目标职责。当前实现为单进程 Python 模块化单体，三个 ASGI 应用共享一份运行时。业务板块互不直接导入，由应用层连接。`tests/test_boundaries.py` 检查依赖方向。

| 包 | 主要入口与约束 |
| --- | --- |
| `hosting` | `build.py` 负责装配和释放，`server.py` 启动三个本机端口。启动前先绑定全部端口 |
| `gateway` | HTTP 与 WebSocket 入站校验，按角色挂载静态资源与接口。管理 API 仅在控制端注册 |
| `studio` | `runtime.py` 连接各项能力。`broadcast.py` 管理语音队列与打断，`rehearsal.py` 组装模型输入。`settings.py` 合并各模块的配置。`screens.py` 分配播放权。`library.py` 保存本地音频 |
| `config` | 通用配置记录、原子替换 JSON 文件、凭据库与提供商目录。业务配置由对应模块定义 |
| `live` | 场次与去重、事件转换。每个连接器接收房间号、事件回调、状态回调。新场次丢弃旧回调 |
| `text` | `generate` 兼容单次文本调用，`complete` 和 `stream` 支持多轮输入和工具提议。Chat Completions 兼容、Anthropic Messages 和 Gemini 三种协议。预设独立于协议 |
| `voice` | `Synthesizer.synthesize` 返回音频与 MIME。Windows、校准音、OpenAI 兼容、Azure、ElevenLabs、MiniMax、豆包 V3、通义千问 |
| `tools` | `Registry.replace` 原子替换同来源的目录并校验 JSON Schema，`invoke` 设置超时。`mcp` 定期刷新并重连。`components` 将调用转给当前主直播页 |
| `playout` | 播出语句标识、进度、暂停、停止、过期检查、字幕分页。无厂商依赖 |
| `avatar` | 语义采样、独立驱动和画面分发。THA3 分解静态立绘一次，缓存最近 96 个姿态的透明 PNG。慢窗口仅保留一个待发送帧。无人观看十秒后卸载 |

## 管理接口

`GET /api/state` 提供端口、场次、播放、画面、工具和素材状态。`GET /api/settings` 返回公开配置和服务预设。`PUT /api/settings/{key}` 分区替换 `profile`、`text`、`voice`、`avatar`、`layout`、`scenes`、`tools` 或 `mcp`。浏览器只收到是否保存了密钥。模型与语音预设是接入模板，未自动探测账户能力。

管理页对 `layout`、`scenes` 和 `tools` 使用 `PATCH /api/settings/{key}`。`expected` 是读取时的完整配置，`value` 为替换值。配置已变化时返回 HTTP 409 和最新的 `current`，不会写入过期修改。原有 `PUT` 保留为无条件替换。

`POST /api/room` 接受 `platform` 和 `room`，返回当前场次 id。`DELETE /api/room/{id}` 仅关闭匹配的场次。模拟器或已授权且运行在本机的抖音中继可向 `POST /api/room/{id}/events` 提交标准事件。中继需自行取得平台授权并将事件转换为以下格式。

```json
{"kind":"gift","user":"夏日汽水","text":"星星 × 3","event_id":"gift-123"}
```

类型可选 `chat`、`gift`、`join`、`follow`、`like`。相同场次保留最近 4096 个事件标识用于去重。未提供标识时逐条生成。B 站直接使用公开连接器，未实现凭据登录。抖音不包含采集客户端。

模型排练和播报队列的契约见下文。`POST /api/preview` 和 `POST /api/say` 接收 `text` 与可选 `mood`。`POST /api/control` 接收 `action` 为 `pause`、`resume`、`stop` 或 `volume`。`POST /api/perform` 与工具 `avatar.perform` 接受同一套表演参数。`POST /api/invoke/{name}` 接收 `arguments` 对象。`POST /api/tracks` 用 `file` 上传素材，`DELETE /api/tracks/{key}` 移除。

## 前端和播放契约

- `web/shared/widgets.js` 定义预设、组件绘制与订阅。`canvas.js` 只处理布局与生命周期。实例以 `kind` 和 `instance` 共同标识，默认编号 1，沿用旧工具名。`items: null` 使用前端默认预设，空数组明确移除全部。布局位置采用剩余可移动空间的比例。管理编辑与直播展示复用同一套绘制逻辑。
- 可选行为在 `web/overlay/components.js` 注册工厂，按需实现 `register`、`reset`、`stop`、`event`、`tracks` 和 `focus`。`music.js` 独立实现曲库点播、队列和语音压低。无页面时组件工具自动注销。新增前端组件无须修改后端类型枚举。
- 三个端口各自使用 `/stream`。管理和直播页接收 `init`、`session`、`event`、`layout`、`tracks`、`playback`、`mirror`。只有主直播页处理 `play`、`pause`、`resume`、`stop` 和 `invoke`，上报 `progress`、`tools`、`result`、`mirror`。主窗口离线中断当前语音，下一窗口接管后续任务。
- 语音默认整句合成，可选 MP3 流式输出。直播页只分析语音轨，约每 40 毫秒报告播放位置、序号和音量。暂停、超时或中断会闭口，旧句和乱序回执无效。ElevenLabs 流式对齐数据有效时按字符时间分页，其他情形在获得总时长后近似分页。表情由手动选择或外部显式语义驱动，未实现自动情绪识别。
- 数字人端只读。THA 帧的首字节为画面缩放百分比，后续为透明 PNG。THA3 以逐行 Up 滤波和游程压缩编码，无二次 WebSocket 压缩。轻量驱动使用 JSON 姿态和本地立绘，支持基础口型和有限的表演。若要新增服务端渲染器，在 `hosting/build.py` 注入工厂，并在形象配置中提供选项。Live2D、Spine、Spout 和 THA4 暂未实现。
- Agent Core、Memory、自动回复以及游戏决策尚未接入。未来可以复用 `Studio.generate`、`Studio.speak`、`Registry.invoke`、`Performance.play` 等入口，外围模块无需引入图状态。

## 模型排练

`text/contracts.py` 定义消息、函数声明、请求和回复。`text/providers.py` 保存预设，`text/service.py` 负责连接和消费 SSE，三个协议文件分别处理请求和响应。`Turn` 的状态只存在于一次请求内。每个协议可接收多轮文本和函数声明，实际模型是否支持仍需验证。接口不保存会话。工具结果需调用方显式提交，服务不会自行执行或重试。

管理端可向 `POST /api/generate` 或 `POST /api/generate/stream` 提交相同的请求。`text` 是当前用户输入，`history` 可选，最多 16 条。`tools` 是可选的已注册工具名称列表，最多 32 个，默认不提供工具。系统提示来自已保存的主播角色。

```json
{
  "text": "还有多久开播？",
  "history": [
    {"role":"user","text":"今晚八点开播。"},
    {"role":"assistant","text":"记下了。"}
  ],
  "tools": ["system.time"]
}
```

普通接口返回 `text`，提供工具时另带 `calls`。流式接口返回逐行 JSON，`delta` 为增量文本，只有 `done: true` 表示这轮完成，`calls` 只出现在完成行。收到 `error`、用户取消或没有完成行即断流时，应丢弃本轮未完成的提议。服务端兼容以普通 JSON 响应流式请求的模型。不会自动重新提交请求。

对外工具名使用请求内别名，避免点号、非 ASCII 名称和截断带来的冲突。别名只在本次请求中有效，返回前恢复注册名，校验完整 JSON 参数及声明。模型层不持有可执行函数。实际调用仍需经过工具目录再次校验。Gemini 的工具调用签名可随提议传回。

## 语音队列

- `POST /api/say` 保持即时送播。`POST /api/queue` 使用相同的 `text` 和 `mood`，成功返回 HTTP 202 和 `id`。该 ID 从入队沿用到播放器回执。`DELETE /api/queue/{id}` 仅能移除待播项。队列状态通过管理端 `GET /api/state` 和 WebSocket `queue` 提供，待播文本只传到管理端，列表预览截取前 64 字。
- `studio.Broadcast` 在提交时绑定语音配置，合成时才读取对应凭据。待播项最多 20 条，存在内存中。当前语句结束、播放失败或超时后才送播下一句。暂停不会推进队列。合成超时为 80 秒，排队合成失败跳过并提示。未启用提前合成时，相邻语句之间有合成间隔。
- 立即送播优先于队列，原等待项保留。`stop`、切场、主播放器断开和关机撤销合成并清空队列。迟到的合成结果通过任务身份丢弃，旧播放器回执仍由 `Playback` 校验。无需工具、模型或 Agent 即可使用。

## 扩展契约

### 模型输入

管理页在生成请求中附带 `target`（`provider`、`url` 和 `model`）。如果另一窗口切换了服务，后端会在向厂商发起请求前拒绝过期配置。外部客户端可省略 `target`，直接使用已保存的模型。流式请求会在开始时固定目标。

`picture` 是 `{ "mime": "image/png", "data": "..." }`，data 仅填 Base64。大小上限 4 MiB 和 1600 万像素。`output_schema` 接受内联对象结构，服务端会在最终回复上校验。流式消费方必须等到 `done` 才能使用 `structured`。不同模型可能要求更严格的结构定义，可用 `text.disabled_features` 关闭 `vision`、`tools`、`stream` 或 `structured`。这是显式能力配置，不会探测账号。

`results` 支持同一次提议的多个结果，重发原问题与相同顺序的工具列表，给每个 `calls` 对象补充 `result` 字符串，保留原 `id`、`name`、`arguments` 和可选 `signature`。回传数据由用户提供，不代表工具实际运行，支持单轮函数调用后的结果反馈，不保留厂商完整对话状态。

```json
{"text":"现在几点？","tools":["system.time"],"results":[{"id":"call1","name":"system.time","arguments":{},"result":"12:00"}]}
```

### 语音与渲染

`voice.streaming` 和 `voice.prefetch` 默认关闭，`favorites` 最多保存 32 项。`Speech.bind` 固定提交时的目标和音色，返回完整音频或异步音频块。`Buffer` 支持多次读取，单句上限 32 MiB 和 16000 个时间标记。流式 MP3 使用浏览器 MediaSource，未支持时使用原生播放器，能否提前开播取决于浏览器。`/api/preview` 返回 `X-Audio-Bytes`，可解析 WAV 另附 `X-Audio-Duration`、`X-Audio-Rate`、`X-Audio-Channels`。一条预备音频最多占用一个额外合成槽。停止与切场同时撤销当前及预备传输。`avatar.fps` 为 15 至 60 的帧率上限。状态中的 `render_ms` 是最近 120 次渲染请求的中位耗时，`replaced` 按客户端计数。

### 工具权限与场景

`tools.limit` 默认为 8，`tools.overrides` 按完整工具名保存 `access`、`parallel` 和 `seconds`。默认允许提议与调用，单工具同时运行 1 次，20 秒超时。`manual` 仅允许经本机管理接口发起，`disabled` 阻止注册表调用。策略不影响已运行任务或独立组件本地行为。并发过限立即拒绝。`/api/state` 的 `execution` 包含策略、运行计数及最近 100 次调用的名称、耗时与状态，参数和结果不存入记录。

`scenes.layouts` 最多容纳 24 个命名布局，仅保存在管理端配置。`layout` 是独立的已发布快照。`instance` 在 1 至 64 之间，副本使用 `kind_编号` 作为状态键和工具前缀。`opacity` 为 0.15 至 1，`label` 最长 20 字。标题适用于弹幕与点歌。加载场景不恢复倒计时或点歌队列。平台适配已增加 B 站点赞、醒目留言和大航海事件的离线样例。
