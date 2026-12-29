# 参与开发

[文档索引](README.md) · [架构](architecture/overview.md) · [迭代计划](plugin-migration.md)

## 一次迭代怎样落地

1. 用一句话写出最小可观察结果，再列出一个失败场景。例如提供者初始化中途失败时，已登记的服务不得被消费者使用。
2. 在设计文档中约定公开接口、依赖、谁拥有资源、如何报告错误。会长期影响边界的决策写成 ADR。新投入使用的接口必须有调用示例。
3. 先写会失败的契约测试，再实现最小行为。测试按实际入口运行，避免仅检查内部容器。每次只移交一组资源的所有权。
4. 完成离线回归，更新文档里的已交付范围。提交按能力拆分，保留可运行的工作台。远程发布另行安排。

## 依赖边界

| 代码 | 允许的项目内依赖 |
| --- | --- |
| `kernel` | 仅自身和 Python 标准库。禁止业务、Web、模型 SDK 和工作流框架 |
| `contracts` | 自身、Python 标准库与 Kernel 的公开声明。领域实现留在业务模块 |
| `agent` | 自身、标准库、`contracts`、`kernel` |
| `activity`、`cognition` | 自身、标准库、`contracts`、`kernel` |
| `config` | 自身 |
| `live`、`text`、`voice`、`tools`、`avatar`、`playout` | 自身与 `config`，禁止相互导入 |
| `studio` | 领域模块、`config`、`contracts`、`activity` 与 `cognition`，提供组合业务和工作台视图 |
| `plugins` | 内核、契约、`agent`、`activity`、`cognition`、配置、领域模块与 `studio`，登记各项能力和资源 |
| `gateway` | `studio`、领域类型、`config` 和 `contracts`，负责 HTTP 与 WebSocket |
| `hosting` | `kernel`、`contracts`、`plugins`、`studio`、`gateway`，选择内置定义、装配网关和管理监听端口 |

[边界测试](../tests/test_boundaries.py) 随迁移更新。跨插件协作通过契约和显式依赖完成。查看[启动实例与替换服务](plugin-development/studio.md)。不要在插件中保存全局 Context，或把某次激活的服务实例缓存到下一次激活。浏览器组件的资源由页面管理，叠加层和数字人不能请求管理接口。

## 修改现有模块

- 模型和语音新增协议时，先声明能力、参数和错误映射。预设与协议独立，凭据只从 `Vault` 读取，用 HTTP 替身覆盖正常和异常响应。
- 新平台先做消息归一化和取消测试，再验证切场与过期回调。工具按来源分组并声明参数，所有外部调用走注册表，断连撤回本组。
- 驱动解释 `Pose`，语义动作进入 `Cue`，播放回执决定口型。编辑布局与发布分开，多窗口写入先比较快照。涉及对外行为的变更同步修改[领域契约](contracts/domains.md)和[网关参考](contracts/gateway.md)。

## 每次迭代的验收

在仓库根目录使用 PowerShell 7。首次准备环境见[首页](../README.md)。测试不需要真实直播间和云账户。

```powershell
$env:PYTHONPATH = 'src'
.venv/Scripts/python.exe -X utf8 -m unittest discover -s tests -p 'test_kernel*.py' -v
.venv/Scripts/python.exe -X utf8 -m unittest tests.test_plugin_config tests.test_tool_retirement tests.test_studio_plugins tests.test_plugin_management -v
.venv/Scripts/python.exe -X utf8 -m unittest discover -s tests -v
.venv/Scripts/ruff.exe check .
.venv/Scripts/ruff.exe format --check .
uv lock --check
uv pip check
.venv/Scripts/python.exe -X utf8 scripts/doctor.py
git diff --check
```

有 THA3 依赖和权重时，先设置 `$env:FEINA_TEST_THA = '1'` 再跑全量测试，并追加 `scripts/doctor.py --tha`。缺少权重时，记录跳过了哪些用例。改动浏览器、音频链路或数字人时补跑对应专项验收。

```powershell
.venv/Scripts/python.exe -X utf8 tests/browser.py
.venv/Scripts/python.exe -X utf8 scripts/benchmark_avatar.py --frames 48
.venv/Scripts/python.exe -X utf8 scripts/package.py
```

浏览器回归使用 Windows、系统音色、THA3、Edge、Node 和可由 `require` 找到的 Playwright。测试使用临时数据目录，本地模型替身和 19384 至 19386 端口，截图写到 `var/`。随后使用全新的临时目录重新启动，在两个窗口验证配置的备份与恢复。源码分发包位于 `var/dist`，不含虚拟环境、模型、凭据或运行数据。改动文档目录后检查包内链接和 [上游许可](NOTICE-avatar.md)。


## 多智能体专项回归

```powershell
$env:PYTHONPATH = 'src;.'
.venv/Scripts/python.exe -X utf8 -m unittest tests.test_streamer -v
.venv/Scripts/python.exe -X utf8 scripts/soak_streamer.py --seconds 360 --burst
.venv/Scripts/python.exe -X utf8 scripts/soak_streamer.py --seconds 7200
```

持续排练使用独立临时数据目录、实际调度器和离线星图。`--burst` 每 30 秒加入 500 条互动及一项委托，检查错误、积压、自动开局和下播回收。不加该选项时不注入观众。脚本按实际秒数运行。单元测试中的两小时活动计时模拟另行计数。更多细节见[运行说明](architecture/streamer/implementation.md)。
