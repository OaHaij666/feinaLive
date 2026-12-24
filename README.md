# FeinaLive 2.0

本机 AI 数字人直播工作台。管理页配置直播，叠加层播放语音和显示组件，数字人独立输出透明画面。游戏画面由 OBS 捕获，三个来源由主播在 OBS 里手动拼合。

打开[智能活动](http://127.0.0.1:9280/#activities)，选择「离线排练」就能看到主播开场、接收战报、回应弹幕。默认只发字幕，无需模型密钥。接入语言模型后，主播和游戏可以分别思考。游戏根据目标使用获准的工具，主播决定何时开口。启动工作台不会自动启动活动。

[第一次智能开播](docs/runtime.md#智能活动) · [本地星图游戏](docs/runtime.md#本地星图游戏) · [插件管理](http://127.0.0.1:9280/#plugins)

## 第一次运行

Windows 上安装 uv 后双击 `setup.cmd`，选 `L` 使用轻量立绘，或选 `T` 安装 THA3 并下载校验权重。完成后双击 `start.cmd`。前端直接使用浏览器 ES 模块，无需构建。

也可以在仓库根目录用 PowerShell 7 启动轻量版。项目使用 Python 3.12 和本地 `.venv`。

```powershell
uv sync --locked --python 3.12 --inexact
.venv/Scripts/python.exe -X utf8 run.py
```

| 打开页面 | 用途 |
| --- | --- |
| [工作台](http://127.0.0.1:9280/) | 连接模拟房间，编辑布局，生成回复或手动输入台词 |
| [直播叠加层](http://127.0.0.1:9281/) | 显示互动组件，主窗口负责播放和执行组件工具 |
| [透明数字人](http://127.0.0.1:9282/) | 独立浏览器源，只输出画面 |

第一次先打开这三个页面，在工作台连接模拟房间，发送一条弹幕，再送播一句话。直播页应显示弹幕，数字人口型应跟随实际播放。详见[排练与排错](docs/runtime.md)。

系统默认只监听本机回环地址。请勿把管理端映射到公网。`var/` 保存本地配置、插件选择、曲库、权重和日志，云服务密钥由系统凭据库存储。接入远程服务前请确认发送内容与费用。

## 参与开发

- [文档索引](docs/README.md) 按使用、开发和架构三个场景导航。
- [架构总览](docs/architecture/overview.md) 展示工作台的信号流向与插件依赖。
- [活动与认知](docs/plugin-development/activities.md) 说明如何装配独立活动、路由动态与协调动作。
- [工作台插件实操](docs/plugin-development/studio.md) 在临时目录停用、恢复工具，不启动网络监听。
- [最小插件示例](docs/plugin-development/quickstart.md) 用两个纯 Python 插件验证装配与回收。
- [插件通信示例](docs/plugin-development/communication.md) 演示公告转换、策略判断和发布通知。
- [开发与验收](docs/development.md) 列出依赖边界、测试和分发命令。
- [数字人来源与许可](docs/NOTICE-avatar.md) 记录立绘、实现和模型的出处。
