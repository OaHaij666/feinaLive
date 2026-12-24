# 系统架构

[文档索引](../README.md) · [内核设计](kernel.md) · [迁移计划](../plugin-migration.md)

## 现在怎样播出

运行 `run.py` 时，[server.py](../../src/feina/hosting/server.py) 先绑定三个本机端口，再由 [build.py](../../src/feina/hosting/build.py) 创建唯一的 `Studio`。三个 ASGI 应用共享它，每个页面仅能访问该角色需要的接口。独立的 Kernel 示例与测试不接管这条启动路径。

```mermaid
flowchart LR
    Control[管理端 9280] -->|配置、手动指令| Studio[Studio]
    Live[直播平台] -->|统一事件| Studio
    Studio -->|请求与提议| Text[文本模型]
    Studio -->|校验与执行| Tools[工具注册表]
    Tools --> MCP[MCP 连接]
    Studio -->|文本| Voice[语音合成]
    Voice -->|音频| Broadcast[播出协调]
    Broadcast -->|播放指令| Overlay[叠加层 9281]
    Studio -->|事件与布局| Overlay
    Tools <-->|组件调用与回包| Overlay
    Overlay -->|实际播放进度| Playback[Playback]
    Playback -->|口型电平| Avatar[表演与渲染]
    Avatar --> Portrait[透明数字人 9282]
    Overlay --> OBS[OBS 手动合成]
    Portrait --> OBS
    Game[游戏画面] --> OBS
```

**切场与断线**　场次标识隔离事件，主直播页拥有播放权和组件工具。切换场次会终止播报，旧播放器的回执不能推进下一句。管理端试听不进入直播队列。

**组件自治**　组件可以完全在浏览器本地运行，也可以订阅直播事件或声明工具。点歌队列属于前端组件。管理操作走工作台，不通过管理员弹幕触发。

## 目标装配方式

```mermaid
flowchart TD
    App[应用装配与配置] -->|选择实现| Plugins[能力插件和场景插件]
    App -->|管理实例| K[Kernel]
    Plugins -->|声明依赖| Contracts[领域服务契约和数据类型]
    Plugins -->|申请资源作用域| K
```

箭头表示代码依赖。Kernel 无业务导入，契约不引用具体插件。装配层决定启用哪些实现，业务对象的内部算法仍属于领域模块。只有需要独立启停、替换或贡献能力的边界才成为插件。

| 层次 | 决定什么 | 例子 |
| --- | --- | --- |
| Kernel | 服务何时可见，依赖何时满足，退出由谁清理 | 一个插件实例的任务和清理回调 |
| 公共契约 | 输入、输出、生命周期和错误的业务含义 | 统一直播消息、工具描述、播放回执 |
| 插件 | 具体实现与资源归属 | MCP 连接管理、模型路由、运行循环、游戏扩展 |
| 应用装配 | 实现选择、配置、启动和对外呈现 | 游戏直播预设、本机工作台 |

**三种通信方式**　需要结果时调用有类型的服务。已发生的事实适合发布事件。允许干预的流程才开放有顺序的 Hook。两种扩展点已经在独立内核中实现，见[插件通信示例](../plugin-development/communication.md)。

## 迁移策略

首先验证服务装配与资源回收，再用现有 `Registry` 和 `Connections` 验证真实连接。接入工作台前，必须消除 `Studio` 和 `Settings` 对可替换实例的长期引用。一个资源只能有一个负责关闭的所有者，交接时同步删除旧入口的清理代码。

后续通用 Agent Harness 通过契约调用模型和工具。默认循环允许替换，LangGraph 只属于具体循环实现。主播身份、互动和游戏策略由场景插件提供。记忆读写、决策节点、主动唤醒和中断规则留到各自的设计迭代。迁移期间保留手动工作台和三个端口。
