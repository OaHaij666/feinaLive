# 在工作台里启停和替换插件

[架构与依赖图](../architecture/overview.md) · [Kernel 接口](../architecture/kernel.md) · [运行手册](../runtime.md)

在项目根目录将下面代码保存为 `example.py`。用安装过项目依赖的 Python 3.12 运行。测试使用临时数据目录，只装配 ASGI 应用，不绑定端口、连接直播间或请求模型。

```python
import asyncio
from pathlib import Path
from tempfile import TemporaryDirectory

from feina.contracts.tools import ToolCalls, ToolExecuted
from feina.hosting.build import assemble
from feina.kernel import Plugin
from feina.plugins.tools import SystemTools
from feina.tools import Registry, Tool


class Audit(Plugin):
    id = "example-audit"

    async def setup(self, ctx):
        ctx.on(ToolExecuted, lambda event: print("完成", event.name))


class RehearsalClock(Plugin):
    id = "example-clock"
    requires = (Registry,)

    async def setup(self, ctx):
        async def time(args):
            return {"local": "12:00"}

        registry = ctx.require(Registry)
        registry.replace("system", [Tool("time", "排练时钟", {}, time)])
        ctx.dispose(lambda: registry.retire("system"))


async def main():
    ports = {"control": 9280, "overlay": 9281, "portrait": 9282}
    with TemporaryDirectory() as folder:
        async with assemble(Path.cwd(), Path(folder), ports) as app:
            kernel = app.kernel
            await kernel.load(Audit)
            await kernel.disable("tools")
            print("MCP", kernel.status("mcp").state.value)
            await kernel.enable("tools")
            await kernel.unload("system-tools")
            await kernel.load(RehearsalClock)
            result = await kernel.require(ToolCalls).invoke("system.time", {}, manual=True)
            print(result["local"])
            await kernel.unload("example-clock")
            await kernel.load(SystemTools)
            print("系统工具", kernel.status("system-tools").state.value)


asyncio.run(main())
```

```powershell
$env:PYTHONPATH = 'src'
.venv/Scripts/python.exe -X utf8 example.py
```

预期输出如下。

```text
MCP waiting
完成 system.time
12:00
系统工具 active
```

`manual=True` 仅用于明确的人工操作。自动调用保持默认值。提供新工具时使用独立的分组名，替换同一分组前先撤掉旧贡献者。工具被 Guard 拒绝、未通过执行规则或超时都不会发出成功事件。

## 查找实现

| 入口 | 插件标识与资源 |
| --- | --- |
| [环境与持久化](../../src/feina/plugins/base.py) | `environment` 提供路径、端口和配置声明。`configuration` 拥有 `Store`，`credentials` 提供 `Credentials` |
| [工具](../../src/feina/plugins/tools.py) | `tools` 拥有 `Registry` 和 `ToolCalls`。`system-tools`、`avatar-tools`、`component-tools`、`mcp` 分别贡献工具 |
| [模型服务](../../src/feina/plugins/models.py) | `text` 提供 `Generator`，`voice` 提供 `Synthesizer`。两者独立管理请求和 HTTP 连接 |
| [输入和输出](../../src/feina/plugins/production.py) | `screens` 管连接与主窗口，`library` 管曲库，`live` 管场次，`avatar` 管表演与渲染，`playout` 管时钟，`lip-sync` 连接口型，`broadcast` 管队列 |
| [装配入口](../../src/feina/hosting/build.py) | `gateway` 提供三个 ASGI 应用。宿主保留监听端口和只读工作台视图。旧的 `build` 调用者仍可取得 `Studio` |

`assemble` 根据[安装清单](../../src/feina/hosting/catalog.py)和 `plugins.json` 选择实现。管理页支持内置插件的启停与已登记实现的切换。直接使用 Python 的 `kernel.load` 和 `unload` 适用于独立实验，不持久化到管理清单。重启会创建新实例，不迁移旧队列或自动重放外部调用。主直播页仍连接时可重新提供此前验证过的组件声明。

## 注册配置、画面和组件

宿主从已安装的插件类读取 `settings_policies`。插件通过 `Store.bind` 声明当前激活期的校验或应用回调，并把撤销函数登记到 Context。异步应用回调在保存后执行。插件启动时先读取并应用当前配置，再登记绑定。运行期应用失败可以在 `/api/settings` 查看保存版本和最近成功应用的版本。见[网关契约](../contracts/gateway.md#管理端)。

数字人驱动使用 `Stage.register_driver(Driver(...))` 注册，并登记返回的异步清理函数。游戏画面插件依赖 `GameVideo`，调用 `register(VideoSource(...))` 注册来源和撤销函数。默认来源由浏览器采集。其他插件可通过 `publish(source)` 取得发送函数和停用信号，工作台和直播页通过已有订阅入口显示画面。

前端组件在[共享组件目录](../../web/shared/widgets.js)通过 `registerWidget` 登记名称、初始位置、图标和展示逻辑。可选的 `create` 工厂为主直播页提供工具和可回收的运行时。工作台和直播页使用同一份描述，布局继续保存组件类型和实例号。
