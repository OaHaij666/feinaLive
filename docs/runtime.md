# 运行时边界

架构图标注的是目标职责。当前实现为单进程 Python 模块化单体，三个 ASGI 应用共享一份运行时。业务板块互不直接导入，由应用层连接。`tests/test_boundaries.py` 检查依赖方向。

| 包 | 主要入口与约束 |
| --- | --- |
| `hosting` | `build.py` 负责装配和释放，`server.py` 启动三个本机端口。启动前先绑定全部端口 |
| `gateway` | HTTP 与 WebSocket 入站校验，按角色挂载静态资源与接口。管理 API 仅在控制端注册 |
| `studio` | `runtime.py` 处理切房、生成、送播和打断。`settings.py` 合并各模块的配置。`screens.py` 分配播放权。`library.py` 保存本地音频 |
| `config` | 通用配置记录、原子替换 JSON 文件、凭据库与提供商目录。业务配置由对应模块定义 |
| `live` | 场次与去重、事件转换。每个连接器接收房间号、事件回调、状态回调。新场次丢弃旧回调 |
| `text` | `Generator.generate` 单次文本生成。Chat Completions 兼容、Anthropic Messages 和 Gemini 三种协议。预设独立于协议 |
| `voice` | `Synthesizer.synthesize` 返回音频与 MIME。Windows、校准音、OpenAI 兼容、Azure、ElevenLabs、MiniMax、豆包 V3、通义千问 |
| `tools` | `Registry.replace` 原子替换同来源的目录并校验 JSON Schema，`invoke` 设置超时。`mcp` 定期刷新并重连。`components` 将调用转给当前主直播页 |
| `playout` | 播出语句标识、进度、暂停、停止、过期检查、字幕分页。无厂商依赖 |
| `avatar` | 语义采样、独立驱动和画面分发。THA3 分解静态立绘一次，缓存最近 96 个姿态的透明 PNG。慢窗口仅保留一个待发送帧。无人观看十秒后卸载 |

## 管理接口

`GET /api/state` 提供端口、场次、播放、画面、工具和素材状态。`GET /api/settings` 返回公开配置和服务预设。`PUT /api/settings/{key}` 分区替换 `profile`、`text`、`voice`、`avatar`、`layout` 或 `mcp`。浏览器只收到是否保存了密钥。模型与语音预设是接入模板，未自动探测账户能力。

`POST /api/room` 接受 `platform` 和 `room`，返回当前场次 id。`DELETE /api/room/{id}` 仅关闭匹配的场次。模拟器或已授权且运行在本机的抖音中继可向 `POST /api/room/{id}/events` 提交标准事件。中继需自行取得平台授权并将事件转换为以下格式。

```json
{"kind":"gift","user":"夏日汽水","text":"星星 × 3","event_id":"gift-123"}
```

类型可选 `chat`、`gift`、`join`、`follow`、`like`。相同场次保留最近 4096 个事件标识用于去重。未提供标识时逐条生成。B 站直接使用公开连接器，未实现凭据登录。抖音不包含采集客户端。

`POST /api/generate` 接收 `text`。`POST /api/preview` 和 `POST /api/say` 接收 `text` 与可选 `mood`。`POST /api/control` 接收 `action` 为 `pause`、`resume`、`stop` 或 `volume`。`POST /api/perform` 与工具 `avatar.perform` 接受同一套表演参数。`POST /api/invoke/{name}` 接收 `arguments` 对象。`POST /api/tracks` 用 `file` 上传素材，`DELETE /api/tracks/{key}` 移除。

## 前端和播放契约

- `web/shared/widgets.js` 定义预设、组件绘制与订阅。`canvas.js` 只处理布局与生命周期。每种组件最多一个。`items: null` 使用前端默认预设，空数组明确移除全部。布局位置采用剩余可移动空间的比例。管理编辑与直播展示复用同一套绘制逻辑。
- 可选行为在 `web/overlay/components.js` 注册工厂，按需实现 `register`、`reset`、`stop`、`event`、`tracks` 和 `focus`。`music.js` 独立实现曲库点播、队列和语音压低。无页面时组件工具自动注销。新增前端组件无须修改后端类型枚举。
- 三个端口各自使用 `/stream`。管理和直播页接收 `init`、`session`、`event`、`layout`、`tracks`、`playback`、`mirror`。只有主直播页处理 `play`、`pause`、`resume`、`stop` 和 `invoke`，上报 `progress`、`tools`、`result`、`mirror`。主窗口离线中断当前语音，下一窗口接管后续任务。
- 语音整句合成后送播。直播页只分析语音轨，约每 40 毫秒报告播放位置、序号和音量。暂停、超时或中断会闭口，旧句和乱序回执无效。长字幕按音频时长近似分页，不提供逐字时间戳。表情由手动选择或外部显式语义驱动，未实现自动情绪识别。
- 数字人端只读。THA 帧的首字节为画面缩放百分比，后续为透明 PNG。轻量驱动使用 JSON 姿态和本地立绘，支持基础口型和有限的表演。若要新增服务端渲染器，在 `hosting/build.py` 注入工厂，并在形象配置中提供选项。Live2D、Spine、Spout 和 THA4 暂未实现。
- Agent Core、Memory、自动回复以及游戏决策尚未接入。未来可以复用 `Studio.generate`、`Studio.speak`、`Registry.invoke`、`Performance.play` 等入口，外围模块无需引入图状态。
