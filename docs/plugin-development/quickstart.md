# 插件入门

[Kernel 接口](../architecture/kernel.md) · [事件与 Hook 示例](communication.md) · [开发规则](../development.md)

下面的例子先加载消费者，再加载它需要的提供者。只需要 Python 3.12 标准库和仓库里的 `src`。把代码保存为 `example.py`，从仓库根目录执行。示例不会连接直播平台或调用模型。

```python
import asyncio

from feina.kernel import Context, Kernel, Plugin, State


class Greeting:
    def text(self) -> str:
        return "欢迎来到排练室"


class Provider(Plugin):
    id = "greeting"
    provides = (Greeting,)

    async def setup(self, ctx: Context):
        ctx.provide(Greeting, Greeting())
        ctx.dispose(lambda: print("关闭问候服务"))


class Screen(Plugin):
    id = "screen"
    requires = (Greeting,)

    async def setup(self, ctx: Context):
        print(ctx.require(Greeting).text())
        ctx.dispose(lambda: print("关闭显示插件"))


async def main():
    async with Kernel() as kernel:
        await kernel.load(Screen)
        assert kernel.status("screen").missing == (Greeting,)
        await kernel.load(Provider)
        assert kernel.status("screen").state is State.ACTIVE
        await kernel.disable("greeting")
        assert kernel.status("screen").state is State.WAITING
        await kernel.enable("greeting")
        assert kernel.status("screen").state is State.ACTIVE


asyncio.run(main())
```

```powershell
$env:PYTHONPATH = 'src'
.venv/Scripts/python.exe -X utf8 example.py
```

应看到两轮相同输出。第一轮由禁用触发清理，第二轮由退出 `async with` 触发。

```text
欢迎来到排练室
关闭显示插件
关闭问候服务
```

## 从示例迁移到真实插件

1. **挑出最小依赖。** 如果只需要向工具目录发布工具，声明目录写接口即可。消费者只保留当前实例的引用。
2. **先登记清理。** 得到连接管理器后立即 `ctx.dispose(manager.close)`，再尝试连接。即便连接中途抛错，清理也会执行。
3. **任务只交给一个所有者。** 自己创建的后台循环用 `ctx.task(worker())`。管理器内部维护的任务由它的 `close` 等待。后台循环必须响应取消。
4. **测试第二次启用。** 确认旧任务已经停止，服务只注册一次。再覆盖缺依赖、初始化失败和退出异常。将访问外部系统的代码留在插件内。
