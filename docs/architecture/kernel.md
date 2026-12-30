# Kernel 设计与接口

[架构总览](overview.md) · [最小插件](../plugin-development/quickstart.md) · [资源所有权决策](../decisions/002-plugin-lifecycle.md)

Kernel 在一个 Python 进程、一条 asyncio 事件循环内管理可信插件。每个 Kernel 独立保存服务与实例，不依赖网络、磁盘、业务类型、第三方库或全局容器。[工作台装配](../../src/feina/hosting/build.py)和最小示例使用同一套内核。

## 插件声明

插件继承 `Plugin`，用类属性 `id` 标识定义，`requires` 和 `provides` 是服务键元组。键使用契约类型本身，允许 Python 类或 `Protocol`。同名但独立定义的类型是不同的键。内核按键匹配依赖，调用方负责用静态检查和契约测试验证实现的行为。

`await kernel.load(Provider)` 提交的是插件类。内核先校验声明，再按需无参构造实例，调用 `await instance.setup(ctx)`。这样重启时能创建新实例，无需猜测怎样复制旧对象。插件配置可通过独立服务提供。加载本地目录、包发现、可选依赖和热迁移留到后续场景。

## Python 管理接口

| 调用 | 约定 |
| --- | --- |
| `await kernel.load(PluginClass, enabled=True)` | 默认请求启用，依赖不足时等待。传 `enabled=False` 只登记定义，不构造实例、不运行 `setup` |
| `kernel.status(id)` | 只读快照，含 `id`、`state`、`missing`、`error` 和 `blocked`。清理失败时 `blocked` 为真，禁止重新启用或卸载 |
| `kernel.listeners(EventType)` | 事件监听器快照，包含插件 ID、回调名，优先级为 `None` |
| `kernel.hooks(key)` | Hook 快照，包含插件 ID、回调名与优先级，按实际执行顺序排列 |
| `kernel.require(Service)` | 装配层读取当前已发布的单一服务。服务不可用时抛 `LookupError` |
| `await kernel.disable(id)` | 保留定义，先停依赖者，阻止本插件自动恢复 |
| `await kernel.enable(id)` | 重新请求启用。初始化失败且回滚成功的实例可显式重试 |
| `await kernel.unload(id)` | 停止并移除定义，释放服务键供另一提供者使用 |
| `await kernel.shutdown()` | 终止当前内核，逆序回收，重复调用安全。也可使用 `async with Kernel()` |

注册和停用的状态变更串行执行。插件初始化在独立任务中运行，等待默认上限 30 秒，无关插件可同时启动。初始化、清理、事件监听器、Hook 和 `ctx.task` 及其继承上下文的子任务不能在同一内核中发起生命周期变更。此类调用会立即抛 `RuntimeError`，避免等待自身退出。启停请求由外部装配层处理。状态查询和普通派发不占用管理锁。服务引用只在当前激活期有效，调用方不可跨重载缓存。状态快照不保留异常正文或连接信息。

## 插件可见的 Context

| 调用 | 生命周期 |
| --- | --- |
| `ctx.require(Service)` | 只允许读取已声明的必要依赖，返回初始化时绑定的实例 |
| `ctx.provide(Service, value)` | 只在 `setup` 中调用。拒绝 `None`、未声明的键、重复提供或漏提供 |
| `ctx.task(coroutine)` | 返回并跟踪 asyncio 任务。退出时先取消所有存活任务并等待，运行中任务异常按插件标识和异常类型记录 |
| `ctx.on(EventType, callback)` | 订阅冻结数据类，返回幂等撤销函数 |
| `await ctx.emit(event)` | 并发通知并等待，监听器错误隔离，无业务返回值 |
| `ctx.hook(key, callback, priority=0)` | 登记 Transform 或 Guard，返回幂等撤销函数 |
| `await ctx.apply(key, value)` | 依次转换，每步校验声明的类型，空链原样返回 |
| `await ctx.check(key, value)` | 严格布尔判断，遇到拒绝立即返回 `False`，空链通过 |
| `ctx.retiring` | 只读。整条停止链确定后即为真，可在异步检查返回时再次确认能否接收新调用 |
| `ctx.dispose(callback)` | 登记无参同步或异步回调，退出时逆序调用，每项至多一次 |

`setup` 返回成功之前，暂存的服务**全部不可见**。初始化抛错或被取消时，释放已登记资源。这个保证不覆盖插件直接执行的外部操作。先登记补偿动作，再启动连接或订阅。内核无法自动撤销外部请求。

## 监听器与 Hook 的生命周期

`setup` 中可以登记服务、监听器和 Hook。全部声明检查通过后，内核一次性公开它们。只有激活的 Context 可以发起派发，初始化或关闭期间发起调用会抛 `RuntimeError`。在激活期间仍可新增或撤销处理器。

每个内核都有独立的处理器目录。事件按具体类型匹配，Hook 按声明对象匹配。先取快照，按优先级降序运行 Hook，同优先级按发布顺序。新加入的回调等到下一次派发才参与。异常原样交给调用者，过期的 Hook 链不能交出转换结果或允许操作。普通事件监听器出错只记录插件 ID 和异常类别。调用方的取消有独立语义，不能被下游许可结果覆盖。

每个回调由发起与接收实例共同跟踪。停止任一实例都会撤下它的订阅，取消相关回调并等到它们退出，再清理资源。其他插件的独立监听器仍可运行。更详细的规则见 [ADR 003](../decisions/003-events-and-hooks.md) 与[示例](../plugin-development/communication.md)。

## 依赖与故障

```mermaid
stateDiagram-v2
    [*] --> Waiting: 注册并启用
    Waiting --> Starting: 必要服务齐备
    Waiting --> Disabled: 主动禁用
    Starting --> Active: 发布全部服务
    Starting --> Failed: 构造或初始化失败
    Active --> Stopping: 禁用、依赖停止或退出
    Stopping --> Waiting: 等待依赖恢复
    Stopping --> Disabled: 主动禁用或退出
    Stopping --> Failed: 释放资源失败
    Disabled --> Waiting: 显式启用
    Failed --> Waiting: 回滚成功后显式重试
    Disabled --> [*]: 移除定义
```

- 声明错误在修改注册表之前拒绝。重复 ID、重复服务和依赖环必须能定位冲突插件。已禁用的定义仍保留提供权，替换实现先卸载。
- 必要依赖缺失是正常状态。依赖恢复时只重启仍在等待的消费者。先按逆拓扑序停用，再按正序激活，保证停止消费者时提供者仍可完成清理。
- 启动异常回报给管理操作的调用方。失败实例保留 `Failed` 诊断，独立插件继续运行。重试创建新实例。取消启动也要完成回滚。
- 停用开始时先阻止插件外部查找整条链上的服务。随后按逆拓扑顺序逐个撤销发布、关闭作用域。消费者清理期间仍可使用未释放的提供者。某项清理失败时继续回收其他资源，汇总错误。不能确认释放成功时锁定该实例，禁止自动重启。

## 调用者如何处理错误

声明错误使用 `TypeError` 或 `ValueError`。按不存在的插件 ID 操作会抛 `KeyError`。启动和释放失败用 `ExceptionGroup` 汇总。同一次装配可能激活多个消费者，某个消费者失败不会撤销已正常发布的提供者。调用者应查询失败插件的 `status`，修复后对该 ID 执行 `enable`，不要重复 `load`。

初始化超时或被取消时禁止发布暂存服务。内核继续跟踪初始化任务及回滚，并保护该任务的必要依赖。取消请求会等待回滚结束或清理期限，再向调用者传回 `CancelledError`。停用过程中取消管理请求，会等待停止链退出或达到清理期限。任务退出抛错和清理回调失败会锁定该插件，继续释放其余资源。在同一 Kernel 中不能重新启用或移除该故障定义。普通运行期后台任务报错只记录异常类别，按插件自身的业务策略决定是否重试。

## 验收边界

退场从标记整条依赖链开始。服务拒绝新查询，事件跳过即将退出的监听器，含退场 Hook 的调用抛出 `HookUnavailable`。清理期间的资源访问仅限当前退场链的清理任务。当前 API 管服务的发布和资源归属。业务服务要自行设计在途请求的拒绝、超时和终止策略。已有 Python 引用无法被强制撤回，插件需要配合取消。清理等待默认最多 125 秒。超出等待期限后，无关插件仍可启停。待清理的实例继续退场，相关提供者在清理结束前不能停用。内核不会强制中止原生调用，外部 I/O 仍应自行设置时限。`ctx.dispose` 应直接登记资源关闭函数，清理开始后 Context 已关闭。具体示例见[工作台服务与在途调用](../decisions/004-studio-activation.md)。
