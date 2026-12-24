# Kernel 设计与接口

[架构总览](overview.md) · [最小插件](../plugin-development/quickstart.md) · [资源所有权决策](../decisions/002-plugin-lifecycle.md)

Kernel 在一个 Python 进程、一条 asyncio 事件循环内管理可信插件。每个 Kernel 独立保存服务与实例，不依赖网络、磁盘、业务类型、第三方库或全局容器。工作台尚未切换到这个入口。

## 插件声明

插件继承 `Plugin`，用类属性 `id` 标识定义，`requires` 和 `provides` 是服务键元组。键使用契约类型本身，允许 Python 类或 `Protocol`。同名但独立定义的类型是不同的键。内核按键匹配依赖，调用方负责用静态检查和契约测试验证实现的行为。

`await kernel.load(Provider)` 提交的是插件类。内核先校验声明，再按需无参构造实例，调用 `await instance.setup(ctx)`。这样重启时能创建新实例，无需猜测怎样复制旧对象。插件配置可通过独立服务提供。加载本地目录、包发现、可选依赖和热迁移留到后续场景。

## Python 管理接口

| 调用 | 约定 |
| --- | --- |
| `await kernel.load(PluginClass)` | 注册并请求启用。依赖不足时等待，补齐后按拓扑序启动 |
| `kernel.status(id)` | 只读快照，含 `id`、`state`、`missing` 和 `error`。后两者分别表示缺少的服务键和异常类型 |
| `kernel.require(Service)` | 装配层读取当前已发布的单一服务。服务不可用时抛 `LookupError` |
| `await kernel.disable(id)` | 保留定义，先停依赖者，阻止本插件自动恢复 |
| `await kernel.enable(id)` | 重新请求启用。初始化失败且回滚成功的实例可显式重试 |
| `await kernel.unload(id)` | 停止并移除定义，释放服务键供另一提供者使用 |
| `await kernel.shutdown()` | 终止当前内核，逆序回收，重复调用安全。也可使用 `async with Kernel()` |

管理操作串行执行。插件只持有自己的 Context，不能在初始化与清理回调中递归等待管理操作。服务引用只在当前激活期有效，调用方不可跨重载缓存。状态快照不保留异常正文或连接信息。

## 插件可见的 Context

| 调用 | 生命周期 |
| --- | --- |
| `ctx.require(Service)` | 只允许读取已声明的必要依赖，返回初始化时绑定的实例 |
| `ctx.provide(Service, value)` | 只在 `setup` 中调用。拒绝 `None`、未声明的键、重复提供或漏提供 |
| `ctx.task(coroutine)` | 返回并跟踪 asyncio 任务。退出时先取消所有存活任务并等待，运行中任务异常按插件标识和异常类型记录 |
| `ctx.dispose(callback)` | 登记无参同步或异步回调，退出时逆序调用，每项至多一次 |

`setup` 返回成功之前，暂存的服务**全部不可见**。初始化抛错或被取消时，释放已登记资源。这个保证不覆盖插件直接执行的外部操作。先登记补偿动作，再启动连接或订阅。内核无法自动撤销外部请求。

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
- 停止时撤下对外服务，关闭该实例的作用域。某项清理失败时继续回收其他资源，汇总错误。不能确认释放成功时锁定该实例，禁止自动重启。

## 调用者如何处理错误

声明错误使用 `TypeError` 或 `ValueError`。按不存在的插件 ID 操作会抛 `KeyError`。启动和释放失败用 `ExceptionGroup` 汇总。同一次装配可能激活多个消费者，某个消费者失败不会撤销已正常发布的提供者。调用者应查询失败插件的 `status`，修复后对该 ID 执行 `enable`，不要重复 `load`。

初始化被取消时，回滚结束后才向调用者传回 `CancelledError`。停用过程中取消管理请求，也会等当前停止链执行完毕。任务退出抛错和清理回调失败会锁定该插件，继续释放其余资源。在同一 Kernel 中不能重新启用或移除该故障定义。普通运行期后台任务报错只记录异常类别，按插件自身的业务策略决定是否重试。

## 验收边界

当前 API 管服务的发布和资源归属。业务服务要自行设计在途请求的拒绝、超时和终止策略。已有 Python 引用无法被强制撤回，插件需要配合取消。清理没有全局强制超时，外部 I/O 要自己设置期限，否则会阻塞后续管理操作。`ctx.dispose` 应直接登记资源关闭函数，清理开始后 Context 已关闭。事件、Hook 和调用隔离各有独立的验收条件，见[迁移计划](../plugin-migration.md)。
