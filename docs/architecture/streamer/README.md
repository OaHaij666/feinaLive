# FeinaLive V2 直播智能体设计

**设计提案 · 2026-12-14 · 以 `8593474` 为实现基线**

直播间没人时，主播也会继续玩。有观众时，它可以一边操作、一边接话，记住答应过什么。观众给出一个有趣的建议，它可以接受、拒绝，或留到下一局。观众听见的始终是同一个人。

本文给出官方单主播场景的建议默认值。仓库当前可运行的是 `host + game` 双活动。下文的角色、消息名、配置和接口用于设计评审，尚未接入运行时。现有行为以 [ADR 007](../../decisions/007-activities.md) 和[运行手册](../../runtime.md)为准。

## 先看一局直播

主播刚决定挑战「不补给，收齐两片星图回港」。一条弹幕飞过来。

> 要不要改走补给站？回去还能剩几格电？

这句话里有两个独立请求。改目标，得由 **Mind** 决定。算能量，可以让 **Task** 在后台比较路线。与此同时，**Focus** 正在执行上一条飞行指令，**Social** 可以先接一句「我也有点心动，先算算这趟划不划算」。

如果飞船已经离港，刚算出的数字可能立即过期。如果主播正在说话，新答案还得等到下个合适的停顿。即使 Mind 同意改道，Focus 也可能已经来不及转向。**让这四件事并行，并让每一句公开表达都有对应的事实依据，是这套设计的核心。** [逐步推演与可复算结果](validation.md#story)

## 阅读路线

| 想确认的事情 | 章节 |
| --- | --- |
| 哪些角色常驻，Activity、Scene、Harness 各管什么 | 本页 · [角色](#roles) 与 [装配](#assembly) |
| 谁可以找谁，哪些消息会唤醒，结果怎么追踪 | [01 · 通信与协作协议](communication.md) |
| 每个角色的推理、工具、触发、退出和失败策略 | [02 · 四类 Agent 的内部 Loop](loops.md) |
| 各自记什么、如何召回、如何忘记，记忆从何处获得证据 | [03 · 上下文与记忆插件](memory.md) |
| 快速反射、说话时机、动作互斥、下播恢复与成本 | [04 · 直播运行与故障处理](operations.md) |
| 同场冲突推演、无人直播、验收用例、从双活动迁移 | [05 · 场景验证与实施顺序](validation.md) |

<a id="roles"></a>
## 一个主播，四类决策权

| 角色 | 官方游戏场景 | 它最终决定什么 | 协作边界 |
| --- | --- | --- | --- |
| **Mind** 自主意图 | 1 个常驻，大部分时间在等事件 | 想做什么，为什么，是否换目标、接受跨时段约定 | 只提交意图和目标。执行进展由活动确认，播出由 Social 决定 |
| **Social** 社交表达 | 1 个常驻，有唯一的自动发言权 | 关注谁，何时开口、说什么、用什么情绪，是否沉默 | 可以直接互动、委派只读查询。涉及未来行动的承诺要先拿到可用的决定 |
| **Focus** 持续活动 | 0 到多个，默认 1 个游戏控制者 | 如何完成当前目标，何时观察、操作、回退、求助或提议换目标 | 每个可写资源同一时刻只有一个控制者。多个独立活动可并行 |
| **Task** 有终点的委托 | 0 到多个，按需创建，默认最多同时 2 个 | 在给定权限、预算、期限内如何取得可核验结果 | 结果回委托方。默认只读，不直接播出，不改全局目标，不接管游戏 |

常驻表示保留活动和状态，可以休眠。无人直播、无后台工作时，常见组合是两个常驻角色加一个游戏活动。两项委托并行时，可能同时有五个运行实例。采用同一个模型服务也要隔离会话、输入、工具和预算。

**边界判断**　「今天建房还是去探险」由 Mind 决定。「建房要去哪儿找木头」由 Focus 自主决定。「要不要开玩笑说今天又要睡露天」由 Social 决定。「查一下这个版本能否种树」可以交给 Task。一次 `scan()` 直接读工具即可。仅当工作需要多步判断、独立等待或独立预算时才创建 Task Agent。

### 谁来保证这个人前后一致

- **同一个角色档案**提供不可由模型改写的身份、表达边界、偏好和禁忌。各个活动只获得完成工作所需的字段。
- **一个有版本的当前目标**由 Mind 提交。Focus 可以拒绝不可执行的目标，也可以在危险时采取授权范围内的局部避险。Social 能提议变更。
- **一个公开发言出口**由 Social 决定自动语音和台词。语音、字幕、口型与表情交给既有播出插件。人工接管优先。快速表情反射不能私自开口。
- **一个可追溯的约定**关联决策、播出和履行证据。例如「我愿意试试」「我已经答应观众」「我做到了」是三个不同事实。

没有任何角色需要读取其他角色的整段私有对话。持有决定权只意味着可以提交相应的变更，权限校验、版本冲突和人工暂停由执行服务强制处理。

## 运行全景

```mermaid
flowchart TB
    P[直播平台与游戏环境] --> R[感知与快速反射]
    R -->|未抑制的信号| A[注意力与路由]
    A --> S[Social · 交流]
    A --> M[Mind · 意图]
    A --> F[Focus · 活动]
    S --> B[台词校验与播出]
    M --> G[目标与约定]
    F --> X[游戏动作与验证]
    B --> C[已播内容]
    G --> D[已确认目标]
    X --> W[实际世界状态]
    C & D & W --> V[按权限提供只读视图]
    R -->|表情| E[数字人表演]
    T[任意获授权的活动] -->|启动工作| L[委托服务]
    L <-->|任务与交付| Q[Task · 有限任务]
    L -->|结果回流| T
    classDef agent fill:#e5f1ff,stroke:#3373bc,color:#183655
    classDef fact fill:#e0f5ef,stroke:#359981,color:#114d42
    class S,M,F,Q agent
    class C,D,W fact
```

图中的委托路径适用于 Mind、Social、Focus。每个角色都能按权限读取底部的视图，具体往来见[通信矩阵](communication.md#matrix)。感知链保留当前「反射先选择动作，再决定是否继续分发」的顺序。关键世界变化和控制消息有独立的确认路径，表情反射不得吞掉它们。控制台的暂停、停止和权限变更直接进入控制服务，不需要模型同意。

### 以下工作默认交给普通插件

| 工作 | 选择这种实现的原因 |
| --- | --- |
| 感知、注意力、反射 | 事件归一、去重、采样、选出一次动作和冷却需要低延迟，规则就能完成大部分工作 |
| 目标版本、消息、委托、唤醒 | 这些事实要能查询、重试、回放和取消。状态转换不能依赖模型记得做 |
| 记忆提取、复盘、索引 | 订阅已确认事实，异步工作。必要时可以委托受限 Task，停用后直播仍能继续 |
| 语音、表演、工具、资源互斥 | 实际时序和调用结果只由持有这些资源的服务确认 |

<a id="assembly"></a>
## 插件如何装成一个主播

**场景是一个普通插件。** 核心只管理服务依赖和资源。官方预设认识 Mind、Social、Focus、Task，通用 Activities 和 Harness 均无需角色枚举。替换游戏、关闭研究能力或另外开发双人直播时，变化集中在场景装配和贡献插件。

| 时机 | 负责人 | 创建或销毁的内容 |
| --- | --- | --- |
| 加载软件 | Kernel 与提供方插件 | 发布服务，登记场景、活动工厂、可发现的能力及版本。此时不创建推理会话 |
| 点击开播 | 场景运行器 | 固定本场角色、插件版本、模型、预算、权限，校验依赖和冲突。生成 `run_id`，先建立通信地址与订阅，再启动活动，最后打开输入 |
| 首轮启动 | 各活动工厂 | 从受限环境组装私有的 `Program`、上下文来源、模型、可选 Harness Session 和输出校验器 |
| 直播期间 | 委托与活动服务 | 创建任务实例、预约唤醒、切换 Focus。每个实例有独立地址和清理函数，同一工厂可多次启动 |
| 下播 | 场景运行器 | 关闭入口、撤销写权限、停止新播报、结算在途动作、保存可恢复记录、逆序回收本场资源。其余插件继续运行 |

开播采用两阶段准备。所有必需提供方都能构造且地址可解析后才打开行动与播出。构造中途失败，按相反顺序撤销注册，不产生游戏动作。可选插件缺失时，说明缺失的能力并从工具清单移除。默认允许无记忆和无 Task 的排练。游戏模式缺失控制能力时要求显式选择旁观或闲聊。

### 一份可评审的场景预设

下面的 YAML 只描述未来装配语义。角色名是场景别名，插件 ID 和能力名是建议值。实际存储继续复用工作台配置，执行权限取预设、操作员授权和工具当前策略的交集。

```yaml
scene: feina.streamer
slots:
  mind:
    provider: feina.mind
    start: on_air
    capabilities: [goal.decide, focus.request, task.request, wake.self]
  social:
    provider: feina.social
    start: on_air
    capabilities: [speech.offer, goal.propose, focus.inspect, task.request]
  focus:
    provider: stars.pilot
    start: on_air
    capabilities: [world.scan, world.fly, goal.propose, task.request]
workers:
  route.compare:
    provider: stars.analyst
    start: on_request
    capabilities: [snapshot.read, route.simulate, task.report]
    max_parallel: 2
```

预设中的 `capabilities` 只展示主要业务授权。发现、收信、回执和读取自身状态由场景按[通信矩阵](communication.md#matrix)另行限定。星图适配器把 `world.inspect` 作为 `focus` 对外提供的只读能力，场景将 Social 的 `focus.inspect` 绑定到这个视图。`world.fly` 在这个例子中绑定游戏适配器，`route.simulate` 只能在快照上计算。选择其他游戏时不需要把星图工具写入 Mind 或 Social 的提示词。

### 应用代码的边界

```python
# 伪代码。沿用 Context 服务依赖和 Activity 的工厂形状。
class PilotPlugin(Plugin):
    id = "stars.pilot"
    requires = (ActivityFactories, StarWorld)

    async def setup(self, ctx):
        factories = ctx.require(ActivityFactories)
        world = ctx.require(StarWorld)
        ctx.dispose(factories.register("stars.pilot", lambda env: Pilot(env, world)))

# Scene 在运行时选定工厂，持有撤销句柄。不同任务使用不同 address。
factory = factories.resolve(slot.provider)
env = run.bind(slot, grants, address)
remove = activities.register(Activity(address, lambda: factory(env), immediate=False))
run.own(remove)
```

`ActivityFactories`、`StarWorld`、`run.bind` 是提议的接口。`Pilot` 实现现有 `Program.step(mail)` 和 `close()`。构造函数不得执行外部动作。环境只含该实例可用的端口、预算和撤销信号，工厂不能拿到其他 Agent 实例。具体领域服务也须在执行时校验本次调用的授权。进程内插件被视为受信代码，工具授权无法沙箱化任意 Python 代码。

按需创建活动实例只操作 Activities。插件的安装、启停和升级仍由管理入口承担，符合 [ADR 003](../../decisions/003-events-and-hooks.md)。初始实现沿用 `Director` 作为管理入口，逐步把[角色条件分支](../../../src/feina/studio/director.py)迁出。详细选择和代价见 [ADR 008 提案](../../decisions/008-streamer-composition.md)。

## 设计借鉴与取舍

N.E.K.O. 的会话发现、受限询问、委托记录和异步汇报影响了本方案。其记忆设计也提供了区分近期经历、事实与反思的思路。参考版本可按 `Project-N-E-K-O/N.E.K.O` 的 `9a998b02`、`docs/zh-CN/architecture/agent-system.md`、`docs/zh-CN/architecture/memory-system.md`、`nekopower/host/task_agents/messaging.py` 定位。

FeinaLive 需要处理真实播出时机、游戏世界的持续变化，以及来自不同观众的并发请求。因此采用最小可见视图、强制版本检查、语音回执和按主体隔离的记忆。首版不要求分进程、全量会话复制或独立向量服务。
