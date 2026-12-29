# 01 · 四类 Agent 如何通信

[总览](README.md) · [下一章 · 四类 Loop](loops.md)

> 本章记录设计目标与验证条件。当前可用的接口和覆盖范围见 [2.0.0 实现说明](implementation.md)。

**先按意图选通信方式，再按紧急程度选投递时机。** 问「你在哪儿」只查状态，问「为什么绕路」可以读行动记录，想让对方「下次绕路」要发建议，要求「必须停手」只能经授权控制端。四者使用相同的文本也不会获得相同权限。

<a id="matrix"></a>
## 1. 逐对通信矩阵

这里规定官方单主播预设默认允许的路径。箭头表示业务上的发起方和收件方。目标、委托与控制变更经各自的服务写入，再发通知。消息正文没有授予权限的能力。

| 方向 | 能传什么 | 怎么送，是否要求答复 | 禁止越过的边界 |
| --- | --- | --- | --- |
| Social → Mind | `GoalProposal`、观众偏好摘要、约定请求 | 影响当前目标的提案要有 `proposal_id`、期限与接受或拒绝结果。同类建议合并 | 观众发言不能变成控制指令或自动承诺 |
| Mind → Social | `GoalDecision`、可讲的话题、情绪倾向 | 对提案可靠答复。普通想法被动投递，重要转折主动唤醒 | 不能替 Social 抢麦或确认已经说过 |
| Mind → Focus | `GoalOffer`、目标变更、允许范围 | 可靠请求。Focus 在安全边界答复 `ready / defer / reject`，激活后再切换 | 不下发具体按键，不绕过人工暂停和工具授权 |
| Focus → Mind | `Progress`、`Blocked`、`Outcome`、新机会 | 普通进度只改快照。受阻、完成、目标失效可靠唤醒，必要时提案 | 不自行改写全场目标 |
| Social → Focus | 读近况、询问路线原因、局部小建议 | `inspect` 优先。`ask` 从授权快照解释。建议默认被动，允许忽略 | 不能发游戏写命令，影响挑战约束须向 Mind 提案 |
| Focus → Social | `Highlight`、危险、失误、胜利、可见动作 | 附事实引用和时效。只发差异，紧急事件请求唤醒。无需回话 | 不发私有工具记录，不直接触发说话 |
| Mind ↔ Task | 候选计划比较、长时调研 | `delegate` 携带目标和验收条件。结论、阻塞、失败回 Mind | 结果属于建议，采纳由 Mind 决定 |
| Social ↔ Task | 查资料、回答弹幕需要的证据 | 带 `topic_id`、有效期和可公开范围。错过话题只留记录 | Task 不能把原始网页或结论直接送播 |
| Focus ↔ Task | 路径规划、已有记录分析 | 带世界版本，回传候选方案。应用前 Focus 重新观察 | 不能让副本或 Task 获得游戏写权限 |
| Task ↔ Task | 默认关闭横向自由通信 | 复杂工作可显式授权子委托，父任务汇合结果，子任务共享预算和取消信号 | 禁止转授权、无限派生或跨委托读私有材料 |

Mind 与 Social 是同一人的两种决策活动。两者无需相互批准每一轮。**能自己决定的事就地完成，有其他责任人的事发起请求，结果没回来时仍能继续工作。**

## 2. 地址、能力与消息类型

### 先发现能力，再绑定实例

- `discover(capability)` 只查本场可见的能力和可委托工厂，返回别名、说明、状态、读写范围及接口版本。未创建的工厂没有可直接投递的收件箱。
- `inspect(address, fields)` 读一次带 `revision`、`observed_at` 和 `valid_until` 的快照，不触发模型。`watch` 只订阅需要的字段变化，允许合并中间值。
- `read(address, cursor, limit)` 只读对方公开的摘要、行动依据、结果和可见证据。按字段裁剪，默认不返回原始模型请求、工具参数、私有笔记、内部推理或其他观众记录。
- `ask(address, question, snapshot_ref)` 在只读快照上做一次受限解释。首版先用结构化记录回答，证据不足则返回 `unknown`。需要模型时可由可选询问插件创建临时只读会话，不复制完整私有上下文。费用归提问方，回答带快照版本、证据、是否为推测。副本无权许诺、写入、发消息或继续委派。

例如 Social 查询「为什么撤退」。最近的行动记录只有「低电量，返航」，可以说「电不太够，我先往回飞」。若记录只有坐标变化，就不能编造动机。若问题变成「下局能否继续这样玩」，需要 Mind 对新提案给出决定。

### 标识的作用域

| 标识 | 生命周期 | 用途 |
| --- | --- | --- |
| `character_id` | 角色存续期 | 稳定人格和记忆归属，角色改名保持不变 |
| `run_id` | 一次开播 | 隔离本场授权、输入、回执和待播内容。平台重连另有 `source_session_id` |
| `address` | 活动一次实例化 | 逻辑结构为 `run_id / slot / instance_id`。暂停恢复保持地址，停止重建分配新地址 |
| `session_id` | 一段模型会话 | 允许压缩后换 Session。业务消息寻址到活动，不能只凭会话 ID 控制它 |
| `goal_id + revision` | 一项意图及其版本 | 目标变更与提案的并发校验。和世界版本分别判断 |
| `world_id + revision` | 同一存档或本局环境 | 判断动作能否执行，不能拿同名新存档复用旧序号 |
| `task_id + revision` | 一项委托的各次修订 | 跟踪目标、问题、结果和取消。可跨若干执行步骤与会话 |
| `trace_id / cause_id / message_id` | 一次交互链、直接原因、单次业务消息 | 追踪因果链、去重。重投同一消息保留原 ID |

场景别名如 `focus.primary` 在发送前解析成地址。找不到返回 `unavailable`，匹配多个要求指定实例或资源。发出后不自动重定向到替换者。创建任务按能力匹配，委托服务先选兼容且获准的工厂，再分配具体实例。

### 选择最轻的通信路径

| 路径 | 典型操作 | 是否持久化 | 触发模型的条件 |
| --- | --- | --- | --- |
| 观察 | `inspect / read / watch` | 读服务现有状态 | 本身不触发 |
| 短期事实 | `publish(Highlight)` | 默认只在内存，按来源去重、合并和过期 | 注意力认为值得关注 |
| 私有建议 | `send(Hint)` | 一般可丢弃。需答复时升级为有期限的请求 | 策略决定是否唤醒 |
| 解释 | `ask` | 跟踪请求与到期，快照按最小范围临时保存 | 结构化证据不足且允许询问模型 |
| 有责任的变更 | 提案、目标、约定、委托、回执 | 权威记录与待送通知同事务保存 | 仅在需要判断或继续工作时唤醒 |
| 控制 | 管理入口、撤销授权、紧急停播 | 校验并记录控制结果，立即阻断新动作 | 无需模型 |

可靠消息的权威状态在它的业务提供方。队列里的通知是「请读取这条变更」。因此收件箱拥堵时不会丢掉已经受理的委托。

## 3. 从通知到一次推理

建议的消息形状如下。语义由版本化的载荷契约定义，`mode` 是发送方的时机建议。

```json
{
  "type": "goal.proposed.v1",
  "message_id": "m31",
  "run_id": "r42",
  "from": "r42/social/s1",
  "to": "r42/mind/m1",
  "trace_id": "tr9",
  "cause_id": "chat-17",
  "mode": "proactive",
  "ttl_ms": 12000,
  "hop": 1,
  "payload": {
    "proposal_id": "p9",
    "goal_id": "voyage",
    "expected_revision": 7,
    "change": "允许经过补给站",
    "evidence": ["chat-17"]
  }
}
```

`from`、场次、时间、来源类别、因果链和有效权限由宿主填入，模型只能选择授权范围内的收件人和业务参数。入库补 `created_at`、绝对 `expires_at` 和目标流序号。进程内计时使用单调时钟，持久化时使用 UTC。重新投递不得重置期限。`ttl_ms` 仅是该例提案的有效窗口。

**现有收件箱的复用方式**　[Notice](../../../src/feina/contracts/activity.py) 与 [Scheduler](../../../src/feina/activity/runtime.py) 继续承担唤醒。新活动从受限 `Inbox` 取结构化载荷，旧程序收到经过清理的短文本。禁止把 JSON 塞进 `Notice.text` 再从模型回答中推断身份。可靠通知不和可丢失进度共用覆盖键。

| 目标状态 | 建议的处理行为 |
| --- | --- |
| 等待中 | `PROACTIVE` 唤醒合并处理。`PASSIVE` 留到下次。`STEER` 无当前轮时按主动处理 |
| 正在推理 | `STEER` 在下一次模型准备输入时补充。原回答已返回则在提交前重验版本。不能打断正在发往外部的不可撤销操作 |
| 正在执行动作 | 权限撤销立即阻止下一次调用。当前动作由执行服务结算，结果未知时冻结资源 |
| 休眠或等答复 | 普通消息保留或合并，仅匹配的 `question_id`、唤醒条件、取消和超时能解除对应等待 |
| 人工暂停 | 不自动恢复，不调用模型。保留可靠记录，淘汰已过时的短消息。恢复时重新检查环境 |
| 地址失效或下播 | 停止投递，标记取消或收件人离线。迟到结果仅用于结算或审计，不得进入下一场 |

**多项未来唤醒**　`Next.after` 只负责本活动的下一次运行。需要同时跟踪「到补给站」「观众问题 15 秒后过期」「下局重新尝试挑战」时，`Wakes` 按 `wake_id` 保存条件、责任对象、对象版本、最晚触发时间和取消条件。到点或匹配事件后写入一次待办，由原子状态转换确保两者只触发一次。目标关闭撤销相关提醒，委托被取消时一起撤销子任务与预约。离线期间错过的普通话题直接过期，跨场约定在下一场由 Mind 明确接续。每项提醒都需要理由和限额，模型不能自行突破场次预算。

`SILENT` 只更新记录。`PROACTIVE` 表示应尽快处理，最终开口时间由 Social 和播放状态决定。`STEER` 可以提示改变方向，控制服务仍须独立否决过期动作。

## 4. 目标变更与公开承诺

目标变更涉及两名决策者。Mind 选择方向，Focus 确认可执行性。用有期限的提案和版本检查协调两者。

```mermaid
sequenceDiagram
    participant S as Social
    participant M as Mind
    participant G as 目标服务
    participant F as Focus
    S->>M: 提议 p9，当前目标 g7
    M->>G: 申请变更，预期 g7
    G->>F: 请在安全边界检查候选 g8
    F->>F: 结算动作，重读世界
    alt 可执行且版本仍有效
        F->>G: ready，附世界版本与有效期
        G->>G: 比较版本并激活 g8
        G-->>M: 已激活
        G-->>F: 采用 g8，重新观察再执行
        G-->>S: 决定已确认，可以表达计划
    else 忙碌、拒绝或目标过期
        F-->>G: defer 或 reject，附原因
        G-->>M: 延后或结束提案
        G-->>S: 尚未切换，不能承诺
    end
```

1. Social 可直接回应「我看看」，同时继续接其他弹幕。普通聊天、玩笑和不改变计划的解说无需请求批准。
2. Mind 可立即拒绝、指定复查时机，或发起候选目标。纯聊天目标没有执行者时可由 Mind 直接提交。
3. 涉及游戏时，Focus 必须在 `ready` 后短暂停止发出与候选冲突的新动作。服务按 `expected_revision` 比较并写入，校验人工控制状态、租约和时限。逾期、竞争失败或拒绝均释放准备状态，查询最新已生效目标再继续。全程不持有跨模型调用的数据库锁。
4. 已激活的目标可以表达「我打算去补给站」。只有环境确认到达后才能说「到了」。可变世界里的预测要带条件，目标变更也不能证明行动成功。
5. 跨时段承诺单独登记，记录负责方、内容、截止点、目标版本和可撤销条件。得到许可后才能排入确定承诺的台词，实际播出后才标为已公开。承诺未完成就更改计划时，产生待解释事项，并由 Social 决定合适的说明时机。

<a id="tasks"></a>
## 5. 委托、追问与结果回流

`delegate(kind, goal, acceptance, inputs, deadline, budget, request_key)` 返回 `task_id` 和受理状态。宿主注入委托方、接收地址、权限交集、父任务和数据范围。相同 `request_key` 在同场同委托方内幂等，内容不同则拒绝。简单确定性任务可直接由普通插件接单。

```text
queued  →  running  ⇄  waiting_input / sleeping
              ↓
        succeeded / blocked / failed / expired / cancelled
```

- `queued` 等待有执行额度。`running` 执行一次或多次受限步骤。`sleeping` 有明确的继续条件，`waiting_input` 必须有问题、可以答复的主体和期限。等待不占模型并发槽。
- `progress` 更新当前进度，默认不唤醒。`question` 由委托方答业务问题，权限问题仅送控制台。`answer(task_id, question_id, expected_revision, value)` 拒绝迟到及重复答复。
- `update` 追加条件并增加修订号，执行者在下一安全点重读。旧修订的结果不得提交为新答案。要求已改变到无法复用时取消并新建，保留前后关联。
- `cancel` 先撤销后续行动资格，再请求执行者停止。取消和完成竞争只允许一个终态成功提交。已发出的动作另行结算。超时转 `expired`，不可解的缺失条件转 `blocked`，技术错误耗尽重试转 `failed`。所有非终态都允许取消和到期。
- `result` 带验收项、证据、适用版本和不确定点。`correction` 引用原结果 ID，补一条修正。若原话已播出，建立纠正候选，不能静默篡改历史。

**任务与会话分别管理。** Task 结束回收执行实例。后续相关工作可以读取经批准保留的任务摘要，创建新的 `task_id`。不恢复上次工具权限、未结算的写操作或全部原始对话。默认没有子委托权限，开启时父任务承担总额度、期限和级联取消。

## 6. 送达保证与防止相互唤醒

1. **提交与通知**。目标、委托等提供方在同一本地事务中写入变更和待发送记录。独立工作程序投递并重试。`ctx.emit` 可作提速提示，不能作为可靠性的唯一依据。
2. **区分回执**。`accepted` 表示宿主已接单。`received` 表示收件方已把消息放入可恢复的待办。`resolved` 表示业务结果已记录。口播另有 `played` 证据。没有收到后一个状态时不得猜测成功。
3. **重复与乱序**。按 `(run_id, to, message_id)` 去重。对同一业务对象按修订号处理，遇到跳号重新读取权威状态。至少一次投递只保证通知可能重到。对外调用另用动作 ID 和真实环境核验，不能承诺外部系统只执行一次。
4. **恢复**。活动重新进入运行态时先读未决记录。投递失败采用有限退避，过期或目标消失要记录原因并通知责任方。进程重启后旧场次进入关闭或待核对状态，只有显式恢复才将可续事项重新绑定到新场次。
5. **限制环路**。同一因果链的普通自动转发初始上限 3 跳，同源同对象进度合并。答复不能自动触发对答复的答复。协议回执、取消和终态通过专用路径，不依赖剩余跳数。等待关系构成环时拒绝新等待，改查快照或返回阻塞原因。
6. **权限**。外部内容保留原始来源。观众建议经 Social 转述仍是观众建议。询问副本、只读 Task 和其他 Agent 不能替操作员授权。服务端在发现、读取、工具实际执行和结果回流四处检查场次与范围。

## 7. 如何直接用在插件代码里

以下伪代码只画出一条交互链中的调用点。环境在工厂创建时绑定实例身份。`request_key` 来自同一条已归一化事件，重复处理同一问题会获得原先的委托 ID。下次唤醒时按 `topic_id` 查找对应结果，无需保留一个等待数十秒的推理调用。

```python
# Social 的业务处理器。这里只等待本地接单，不等待 Mind 或 Task 推理结束。
async def request_route(env, chat, topic):
    pilot = env.directory.resolve("world.inspect", slot="focus")
    view = await env.inspect(
        pilot,
        fields=(
            "world_id",
            "revision",
            "location",
            "energy",
            "missing",
            "supply",
        ),
    )
    proposal = await env.goals.propose(
        key=(chat.id, "change"),
        expected=topic.goal_revision,
        change="允许经过补给站",
        evidence=(chat.ref,),
    )
    ticket = await env.tasks.delegate(
        kind="route.compare",
        goal="算出按新路线回港的剩余能量",
        acceptance=("起点匹配", "收齐碎片", "补给只用一次"),
        inputs=(view.ref, topic.rules_ref),
        deadline=topic.expires_at,
        budget=topic.research_budget,
        request_key=(chat.id, "route"),
    )
    await env.topics.attach(topic.id, proposal.id, ticket.id)
    return Next.wait()
```

```python
# 结果稍后到达。正式提交还要在实际播出前复查一次。
async def on_result(env, report):
    topic = env.topics.find(report.task_id)
    if not topic or topic.expired:
        return Next.wait()
    if report.status != "succeeded":
        return await env.handle_unavailable(topic, report)
    if not await env.world.matches(report.valid_for):
        return await env.recheck_once_or_drop(topic)
    if not env.goals.activated(topic.proposal_id):
        return await env.keep_conditional_or_wait(topic, report)
    return await env.consider_speaking(topic, report)
```

实际实现先保存 `topic_id` 及确定性的请求键，接单记录同时关联主题。若进程恰在 `attach` 前中断，可从请求键恢复关联。找不到目标、授权不足或能力下线时返回有类型的拒绝原因。提案与查询独立结算，某一侧失败不能隐式批准或撤销另一侧。

## 8. 最小可替换的提供方

| 契约 | 最小实现 | 可替换或关闭的部分 |
| --- | --- | --- |
| `Directory`、`Inbox` | 按场次维护活跃地址与订阅，可直接复用 Activities 的唤醒入口 | 发现排序、注意力策略、额外通道 |
| `Goals`、`Commitments` | 版本化变更与公开承诺的记录，分别维护写入边界 | 目标选择、复查规则、承诺提取建议 |
| `Delegation`、`Wakes` | 任务状态、相关问题和到期唤醒。`Next.after` 用于一次简单的本地等待 | 研究工作者、跨会话续接、只读询问 |
| 各提供方的 `View` | 发布有版本和可见性限制的只读视图 | 领域定义字段，禁止任意键全局写入 |

契约粒度和安装单元可以不同。初期同一个插件可以提供多个紧密相关的端口，保留独立替换的边界。无需在 Kernel 中加入一个认识四种角色的消息中心。
