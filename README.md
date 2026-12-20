# FeinaLive 2.0

本机数字人直播工作台。管理端、HTML 叠加层和透明数字人分别运行，游戏画面由 OBS 直接捕获。当前版本可手动排练和播出，尚未接入 Agent Core 与 Memory。

## 运行

本机已有 `.venv` 和权重时，双击 `start.cmd`。首次搭建使用 Python 3.12 与 uv，在仓库根目录执行以下命令。

```powershell
uv sync --locked --extra tha
.venv/Scripts/python.exe -X utf8 scripts/install_tha.py
.venv/Scripts/python.exe -X utf8 run.py
```

仅用轻量立绘时，执行 `uv sync --locked` 并跳过权重下载。启动后可在「语音与形象」选择轻量立绘。Windows 默认使用系统 SAPI，其他平台默认只提供校准音。前端为原生 ES Modules，无需 Node 构建。

| 入口 | 本机地址 | 职责 |
| --- | --- | --- |
| 管理工作台 | [打开管理台](http://127.0.0.1:9280/) | 配置、排练、编辑、试听、手动送播 |
| 直播叠加层 | [打开直播页](http://127.0.0.1:9281/) | OBS 浏览器源，推荐 1920 × 1080，含网页组件、字幕、音乐和 TTS 声音 |
| 透明数字人 | [打开数字人](http://127.0.0.1:9282/) | OBS 独立浏览器源，推荐 512 × 512，透明背景，无重复声音 |

通过 `--base-port 9380` 同时调整三个连续端口，通过 `--data 路径` 切换数据目录。仅监听回环地址，运行在受信任的本机环境。没有远程账户管理，请勿映射到公网。

## 首次排练

1. 打开工作台，选择模拟房间，连接后发送弹幕和礼物。拖动组件、拖右下角缩放、点击 × 移除。保存布局才会推送到直播页。管理台默认用灯塔插画试景。点「试景」可切换为透明棋盘格，插画和留白文字都不会进入 OBS。选中组件后可用方向键微调，按住 Shift 加速。
2. 将直播页和数字人分别作为浏览器源加载，游戏单独捕获。第一个直播页负责出声和执行组件工具。接入 OBS 前先关闭普通浏览器中的直播页。其他窗口只镜像画面和状态。
3. 在工作台输入文本。试听仅在管理端发声。送播会由直播页播放，数字人按实际音频强度驱动口型。若浏览器禁止自动播放，请点击直播页的声音按钮。首次 THA3 初始化有延迟，可先等数字人出现。
4. 在「工具与曲库」添加有权使用的 WAV 或 MP3，单曲不超过 32 MB。点歌组件加载后发送 `点歌 海风` 可请求 `海风.wav`。队列由主窗口持有，切换场次或关闭主窗口会清空。
5. 在「服务与角色」填写模型名和凭据，手动生成回复，可带入播报栏。模型默认关闭。预设中的模型与语音 ID 可按账户可用资源修改。远程生成与合成会向所选服务发送相应文本，可能产生费用。
6. 在「工具与曲库」按行填写 MCP 连接名和 Streamable HTTP 地址，例如 `game http://127.0.0.1:8000/mcp`。保存后自动发现，选择工具、填写 JSON 参数并手动执行。只接入可信服务。

## 工程入口

- [架构讨论稿与原始目标](docs/architecture.md)
- [实现边界、事件与扩展方式](docs/runtime.md)
- [数字人来源说明](docs/NOTICE-avatar.md)

`var/` 保存配置、曲库和模型，已排除版本控制。云服务密钥保存到系统凭据库，按数据目录、能力、厂商和地址隔离。修改服务地址后需为新地址单独配置凭据。不要把凭据写入提示词、MCP URL、布局或日志。

## 验证

```powershell
$env:PYTHONPATH='src'
$env:FEINA_TEST_THA='1'
.venv/Scripts/python.exe -X utf8 -m unittest discover -s tests -v
.venv/Scripts/ruff.exe check .
.venv/Scripts/ruff.exe format --check .
uv lock --check
uv pip check
```

不设置 `FEINA_TEST_THA` 时跳过真实模型测试。完整浏览器测试需要 Windows、系统音色、THA3、Edge、Node 和可被 `require` 解析的 Playwright。执行 `.venv/Scripts/python.exe -X utf8 tests/browser.py`，使用临时数据目录、本地模型协议替身和 19384–19386 端口。执行前确保测试端口空闲。测试截图写入 `var/`。
