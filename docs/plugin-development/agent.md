# 通用 Agent Harness

[文档索引](../README.md) · [ADR 006](../decisions/006-agent-harness.md) · [公共契约](../../src/feina/contracts/agent.py)

## 独立运行

在仓库根目录运行[离线示例](../../scripts/agent_demo.py)。Python 3.12 的 `-S` 选项关闭第三方包加载。示例使用确定性的模型替身和本地加法工具，无需凭据、配置或工作台。

```powershell
$env:PYTHONPATH = 'src'
.venv/Scripts/python.exe -S scripts/agent_demo.py
```

```text
19 + 23 = 42
started -> step -> tools -> step -> completed
```

## 装配

| 插件 | 需要 | 提供 |
| --- | --- | --- |
| `HarnessPlugin` | `Loop` | `Harness` 会话工厂 |
| `DefaultLoopPlugin` | `Model`、`ToolCalls` | `Loop` 默认决策循环与 `LoopBuilder` 会话装配工厂 |
| `TextModelPlugin` | `text.Generator`、`Registry` | `Model` 文本协议适配 |

同一个 Kernel 内每种服务只能有一个提供者。下面的代码用于已经加载 `TextPlugin` 和 `ToolsPlugin` 及其依赖的宿主。工作台已加载这些插件，只有用户启动活动后才运行任务。独立宿主可按下例装配，现有工作台无需再次加载。模型可以调用目录中允许自动执行的工具，装配前应先检查工具权限。

```python
from feina.contracts.agent import Harness
from feina.plugins.agent import DefaultLoopPlugin, HarnessPlugin
from feina.plugins.agent_text import TextModelPlugin


async def install(kernel):
    for plugin in (TextModelPlugin, DefaultLoopPlugin, HarnessPlugin):
        await kernel.load(plugin)


async def ask(kernel, question):
    session = kernel.require(Harness).open(system="简洁回答。")
    try:
        return await session.followup(question)
    finally:
        await session.close()
```

每个宿主只加载一次插件。重复提问可以复用会话。换模型提供者时实现 `Model.decide(prompt)`。换整个循环时卸载 `agent-loop`，再加载一个提供 `Loop` 的插件。依赖恢复后重新获取 `Harness`，旧会话失效。工作台中的模型活动还需要 `LoopBuilder`，它负责为每个会话装配受限的模型与工具。参见[替换测试](../../tests/test_agent.py)。

```python
from feina.contracts.agent import Loop, Turn
from feina.kernel import Plugin


class UpperCase(Plugin):
    id = "upper-case"
    provides = (Loop,)

    async def setup(self, ctx):
        ctx.provide(Loop, self)

    async def run(self, turn: Turn) -> str:
        return turn.input.upper()
```

## 会话与扩展点

在同一个 asyncio 事件循环调用。每个 Session 串行处理 Turn，不同 Session 可以并发。默认循环一次 Step 调用一次模型，同一批工具按声明顺序执行。每轮默认最多 8 步、16 次工具调用，最后一步保留给文本答复。整批调用在执行前检查数量和重复 ID，执行中某个工具失败立即终止，已经执行的副作用无法撤销。超时后应先确认外部状态。

| 调用 | 默认循环的行为 |
| --- | --- |
| `ticket = session.followup('新任务')` | 排队，`await ticket` 读取结果或异常。取消等待票据会取消相应工作 |
| `session.inject('补充事实')` | 仅在下一步加入，不唤醒。没有下一步时留给下一轮 |
| `session.steer('改用中文')` | 当前轮下一步介入，返回 `None`。空闲时等同于 `followup` 并返回票据 |
| `session.cancel()` | 取消当前轮，保留后续队列。不能撤回已发送的外部动作 |
| `await session.close()` | 取消全部，清空对话，拒绝新输入 |

`session.log` 保留最近 1024 条元数据，只有会话 ID、轮次、步骤和阶段。默认历史保留最近 12 对成功问答，可用 `history_limit=0` 禁用。工具批次只在本轮推理中回传，保留调用 ID、参数、结果和签名。会话不落盘。调用者可用 `asyncio.timeout` 限制等待时间。

通过 Kernel 的 Transform 扩展上下文与停止决策。下面的回调只在第一步要求一次复核。

```python
from dataclasses import replace
from feina.contracts.agent import BeforeStep, OnStopping


async def setup(self, ctx):
    ctx.hook(BeforeStep, lambda p: replace(p, system=p.system + "\n标注单位。"))
    ctx.hook(OnStopping, lambda s: replace(s, continuation="复核单位") if s.step == 1 else s)
```

自定义 Loop 自行选择是否使用 `turn.prepare(exchanges)`、`turn.admit(calls)`、`turn.stopping(answer)` 和 `turn.checkpoint()`。分别负责组装并变换输入、检查调用预算、询问是否结束、检查取消。直接返回文本的循环可跳过这些能力。插件属于受信任的进程内代码，实际工具权限始终由注册表执行。Hook 能看到本步输入或答案，避免将这些数据写入日志。
