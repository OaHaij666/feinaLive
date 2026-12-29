# FeinaLive 文档

| 我想做什么 | 从哪里开始 |
| --- | --- |
| 启动工作台、手动排练、检查声音和形象 | [运行手册](runtime.md) |
| 管理启动偏好、修复损坏的配置 | [插件操作](runtime.md#插件管理) · [ADR 005 · 插件选择和故障恢复](decisions/005-plugin-management.md) |
| 了解哪些模块已在运行，哪些还在迁移 | [系统架构](architecture/overview.md) · [迁移计划](plugin-migration.md) |
| 开发和验证多智能体直播 | [运行实现](architecture/streamer/implementation.md) · [设计总览](architecture/streamer/README.md) · [通信](architecture/streamer/communication.md) · [四类 Loop](architecture/streamer/loops.md) · [记忆](architecture/streamer/memory.md) · [ADR 008](decisions/008-streamer-composition.md) |
| 运行独立 Agent、替换循环、扩展步骤 | [Agent Harness](plugin-development/agent.md) · [ADR 006](decisions/006-agent-harness.md) |
| 组合活动、接入反射和场景导演 | [活动与认知](plugin-development/activities.md) · [ADR 007](decisions/007-activities.md) |
| 自己写一个插件并验证退出顺序 | [插件入门](plugin-development/quickstart.md) · [Kernel 设计](architecture/kernel.md) |
| 排练工作台插件的启停与替换 | [工作台插件实操](plugin-development/studio.md) · [ADR 004 · 工作台服务与在途调用](decisions/004-studio-activation.md) |
| 订阅事件、修改输入、阻止操作 | [可运行的通信示例](plugin-development/communication.md) · [ADR 003 · 事件与 Hook](decisions/003-events-and-hooks.md) |
| 修改直播、模型、工具或数字人接口 | [领域契约](contracts/domains.md) · [HTTP 与 WebSocket](contracts/gateway.md) |
| 了解插件边界和生命周期的设计取舍 | [ADR 001 · 装配边界](decisions/001-plugin-architecture.md) · [ADR 002 · 资源归属](decisions/002-plugin-lifecycle.md) |
| 提交改动和运行回归 | [开发规则](development.md) |
| 核对立绘、驱动、权重和上游许可 | [来源说明](NOTICE-avatar.md) |

文档按用途维护。运行手册描述 `run.py` 的现状，领域契约记录当前行为，迁移计划列出尚未交付的能力。遇到需要长期保留的取舍，在 `decisions/` 追加一条记录，写清背景、方案、代价与验证方式。
