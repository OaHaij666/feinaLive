# 插件通信示例

[插件入门](quickstart.md) · [Kernel 接口](../architecture/kernel.md) · [ADR 003](../decisions/003-events-and-hooks.md)

一个公告服务接收文字。先去掉两端空白，再检查长度，发布成功后通知统计插件。停用统计插件不影响公告发布。整个示例仅使用 Python 3.12 标准库和本项目的 `src`，在仓库根目录按[入门示例](quickstart.md)的方式运行即可。

```python
import asyncio
from dataclasses import dataclass

from feina.kernel import Context, Guard, Kernel, Plugin, Transform


# 真实项目中，发布者和订阅者从同一份契约导入这些声明。
EditNotice = Transform(str)
AllowNotice = Guard(str)


@dataclass(frozen=True, slots=True)
class Posted:
    length: int


class Notices:
    def __init__(self, ctx: Context):
        self.ctx = ctx

    async def post(self, text: str) -> bool:
        text = await self.ctx.apply(EditNotice, text)
        if not await self.ctx.check(AllowNotice, text):
            return False
        print(text)
        await self.ctx.emit(Posted(len(text)))
        return True


class Publisher(Plugin):
    id = "publisher"
    provides = (Notices,)

    async def setup(self, ctx: Context):
        ctx.provide(Notices, Notices(ctx))


class Editor(Plugin):
    id = "editor"

    async def setup(self, ctx: Context):
        ctx.hook(EditNotice, str.strip, priority=50)
        ctx.hook(AllowNotice, lambda text: 0 < len(text) <= 20)


class Stats(Plugin):
    id = "stats"

    async def setup(self, ctx: Context):
        ctx.on(Posted, self.count)

    async def count(self, notice: Posted):
        print(f"公告长度 {notice.length}")


async def main():
    async with Kernel() as kernel:
        for plugin in (Publisher, Editor, Stats):
            await kernel.load(plugin)
        assert kernel.listeners(Posted)[0].plugin_id == "stats"
        assert kernel.hooks(EditNotice)[0].priority == 50
        notices = kernel.require(Notices)
        await notices.post("  现在开播  ")
        await notices.post("    ")
        await kernel.disable("stats")
        await notices.post("稍后回来")


asyncio.run(main())
```

预期输出如下。空公告被拒绝，最后一条没有触发统计。

```text
现在开播
公告长度 4
稍后回来
```

## 如何选择接口

- 服务负责执行操作，拥有最终的业务校验和外部副作用。
- `Transform(T)` 用于逐步生成新值，传入与返回的对象都要符合 `T`。建议采用不可变值，避免链失败时已经修改了原对象。
- `Guard(T)` 只接受 `True` 或 `False`。每项检查都通过才允许继续。没有安装策略插件时返回 `True`，强制权限和参数校验应保留在服务中。
- `emit` 通知已经发生的事实。事件使用 `@dataclass(frozen=True)`，字段优先用值类型或元组。冻结只约束字段赋值，不会递归冻结嵌套列表或字典。监听者按确切类型匹配。

两个同样用 `Transform(str)` 声明的对象互相独立。所有插件应导入同一个声明对象。`on` 和 `hook` 都返回无参撤销函数，可重复调用。对同一 Context、同一声明、同一处理器重复注册会抛 `ValueError`。正常卸载由内核自动撤销。

## 调试和卸载

`kernel.listeners(Posted)` 列出已发布的监听器。`kernel.hooks(EditNotice)` 按实际执行顺序给出只读快照。每项只有 `plugin_id`、`handler` 和 `priority`，事件的优先级为 `None`。

`emit` 等待各监听器执行结束。同步处理器应尽快返回，异步处理器需要让出事件循环。耗时工作交给 `ctx.task`，并为 I/O 设置超时。处理器和 `ctx.task` 中发起的同内核启停请求会抛 `RuntimeError`。需要变更插件时，把请求交给独立的管理入口。运行中的进程不能强制终止不配合取消的 Python 代码。

停用会撤销该实例的注册并取消相关调用。`HookUnavailable` 表示一次调用的参与者已经退出，调用者应放弃该次结果。不要自动重放已可能产生副作用的工具调用。显式撤销单个订阅只影响后续调用及尚未执行的回调，已运行的事件监听器可以完成。

真实工具示例见[工作台插件实操](studio.md)和 [Tools 与 MCP 的集成测试](../../tests/test_kernel_mcp.py)。工作台手动调用使用这两个扩展点。
