# 活动与认知插件

[文档索引](../README.md) · [Agent Harness](agent.md) · [ADR 007](../decisions/007-activities.md)

## 活动

`Activity` 是一个可重复创建的程序。它可以是普通异步程序，也可以在内部拥有一个 Agent Session。活动实例拥有自己的收件箱、节奏、状态和清理流程。

```python
from feina.contracts.activity import Activity, Next


class Program:
    async def step(self, messages):
        # 处理本活动收到的 Notice
        return Next.after(5)

    async def close(self):
        pass


activities.register(Activity("research", Program))
await activities.start("research")
```

活动状态为 `running`、`paused`、`finished`、`failed` 或 `stopped`。`pause` 会停止驱动任务并保留程序实例，`resume` 继续同一实例。`stop` 回收程序。切换活动时，新实例创建失败会恢复旧活动。

`Notice` 有 `proactive`、`passive`、`steer` 和 `silent` 四种模式。主动消息唤醒活动，被动消息等下一次自然步骤，steer 优先尝试交给当前活动，silent 只表示已经被接收。带 `key` 的消息会合并，过期消息不会进入程序。

## Agent 活动

Agent 活动从 Harness 创建自己的 Session。活动只获得显式允许的工具集合。模型输出工具调用时会再次检查集合，真正执行经过 Action 仲裁和工具注册表的权限、参数、并发和超时检查。

```text
Agent Activity
  ├── private Session
  ├── private system prompt
  ├── selected tools
  ├── activity-specific context
  └── independent wake-up policy
```

主播和游戏目前是两个 Agent Activity。离线排练使用确定性程序，不需要模型或网络。模型模式使用当前 Text 服务，启动时用户指定 `host_tools` 和 `game_tools`。

## 感知、反射和注意力

`Perception.publish(signal)` 先让 Reflex 插件评分候选反应。反应有冷却时间，执行失败不会抑制后续注意力。成功的反射可以抑制信号继续唤醒认知活动。没有反射接管时，Attention 插件通过 Hook 选择活动和 Notice 模式。

FeinaLive 场景默认把游戏的 critical 与 defeat 信号映射为一次数字人惊讶表现，再把战报投递给主播活动。表达动作使用现有 `avatar.perform` 工具，因此数字人渲染保持在活动之外。

## 行动仲裁

每个动作声明一个资源。共享读取可以并发，可安全中断的动作可以被更高优先级动作抢占。已提交的外部工具调用不能伪造取消，超时或未知结果会锁住资源。调用者必须先确认状态，再调用 `confirm(resource)` 解锁。

这套 MVP 没有替模型决定目标，也没有自动生成长期记忆。目标、工具范围和模式都由场景装配与管理页明确提供。
