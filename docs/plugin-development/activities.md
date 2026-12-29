# 活动与认知插件

[文档索引](../README.md) · [运行手册](../runtime.md#智能活动) · [Agent Harness](agent.md) · [ADR 007](../decisions/007-activities.md)

## 第一个 Activity

`Activity` 描述可以反复启动的程序。工厂每次返回全新实例。程序返回 `Next.wait()` 等消息，`Next.after(seconds)` 在指定时间后再次执行，或 `Next.finish()` 释放资源。以下示例在仓库根目录设置 `PYTHONPATH=src` 后即可运行，只需要 Python 3.12 标准库。

```python
import asyncio
from feina.contracts.activity import Activities, Activity, Next, Notice
from feina.kernel import Kernel, Plugin
from feina.plugins.activities import ActivityPlugin


class Program:
    async def step(self, messages):
        print([m.text for m in messages])
        return Next.wait()

    async def close(self):
        pass


class Example(Plugin):
    id = "example"
    requires = (Activities,)

    async def setup(self, ctx):
        activities = ctx.require(Activities)
        ctx.dispose(activities.register(Activity("research", Program, immediate=False)))


async def main():
    async with Kernel() as kernel:
        await kernel.load(ActivityPlugin)
        await kernel.load(Example)
        activities = kernel.require(Activities)
        await activities.start("research")
        activities.send("research", Notice("hello"))
        async with asyncio.timeout(1):
            while activities.view("research").steps == 0:
                await asyncio.sleep(0)
        await kernel.disable("example")


asyncio.run(main())
```

每个运行中的活动只有一个驱动任务。`pause` 取消当前步骤并保留实例，`resume` 继续使用该实例。被中断的步骤不会自动重放。`stop` 回收程序，`switch(old, new)` 暂停原活动并启动或恢复另一个活动。目标构造失败时原活动继续运行。活动的 `step` 不应等待自己停用，完成时返回 `Next.finish()`。运行中可用 `view` 读取状态、已完成步数、待处理数、丢弃数和错误类型。

| `Notice.mode` | 投递行为 |
| --- | --- |
| `PROACTIVE` | 入队并唤醒。等待中的程序收到一批消息 |
| `PASSIVE` | 不触发推理，等下次自然步骤 |
| `STEER` | 忙碌时尝试交给 `program.steer`。未接收则入队唤醒 |
| `SILENT` | 不向活动投递 |

收件箱最多 32 条，按来源和非空 `key` 合并，清除过期消息，溢出时优先保留高分消息。暂停期间仅排队。用例见[调度测试](../../tests/test_activities.py)。

## 接入多智能体场景

管理页默认使用 `streamer` 预设。通过 `ActivityFactories` 注册角色工厂，插件可以独立替换意图、交流、执行者或委托处理器。见[可运行的角色替换示例](../architecture/streamer/implementation.md#extension)。多智能体模式使用独立的结构化记忆插件。已派发且结果未知的写操作另有本机持久记录。

## 经典场景如何从活动接入 Agent

[AgentProgram](../../src/feina/activity/agent.py) 用 `LoopBuilder` 和 `Harness.open(loop=...)` 创建私有会话。`Scope` 对模型声明和实际调用分别检查工具范围。活动上下文可以指定模型 ID，复用同一服务的 URL、协议和凭据。真实调用通过 `Actions` 和 `ToolCalls`，仍受注册表的自动权限、参数、并发和超时限制。

[场景插件](../../src/feina/plugins/scene.py) 分开注册主播和游戏策略、平台输入、表情反射、模型、笔记和播出。模型桥卸载时结束模型场景，离线排练可以继续。停用游戏活动只结束本场游戏，停用主播活动结束整场。停用播出桥会撤下场景语句，保留手动队列。后续台词可用字幕显示。每场拥有独立标识，活动按场次和角色寻址。

[角色策略](../../src/feina/studio/roles.py) 约定模型最终返回 JSON。主播输出 `say`、`mood`，也可提供 `suggest` 和 `activity`。空台词表示沉默。游戏输出 `report`、`delivery`、`event`、`next`。`continue` 按配置继续，`wait` 等候新信号，`finish` 结束。模型可调用工具后再作答。格式不合规会中止对应活动。默认每轮最多 8 步、6 次工具调用，每个活动默认 30 轮。可在[场景测试](../../tests/test_show.py)查看独立会话、真实本地 MCP 和手动控制的交互。

## 信号与动作

`scene-live` 订阅平台连接和模拟房间共同使用的去重入口。`Perception.publish(signal)` 先检查场次、标识和时效，再用 `ReflexPlan` 选择可用的最高分动作。成功执行后进入冷却，只有声明 `suppress=True` 的成功反射能抑制后续投递。`AttentionPlan` 决定将信号送到哪些活动。内置规则会用 `avatar.perform` 表现礼物、关注、遇险和胜负。直播弹幕、礼物、关注可唤醒主播，进场和点赞作为背景。`game-state` 信号只送给本场游戏，游戏向主播另发简短战报。

`Actions.run` 支持共享、独占、优先级和可安全中断的本地工作。`Actions.invoke` 对已派发的工具等待结果。独占动作超时会在本次仲裁服务实例中锁住对应资源，管理页核对后才可解除。手动调用仍由独立的注册表入口处理。服务重启不会恢复内存锁，重启前要自行核对外部状态。参见[资源仲裁与反射测试](../../tests/test_cognition.py)。

经典场景使用用户编辑的角色笔记和有界会话历史。笔记按角色名在本机保存，主播在生成时读取。自动提取、跨场总结和向量检索未启用。游戏读取自己的目标和工具反馈，独立于主播笔记。
