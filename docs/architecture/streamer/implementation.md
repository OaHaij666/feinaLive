# FeinaLive 2.0.0 多智能体运行说明

[操作手册](../../runtime.md#智能活动) · [架构决策](../../decisions/008-streamer-composition.md) · [HTTP 和 WebSocket](../../contracts/gateway.md) · [验证场景](validation.md)

## 从一条弹幕追到一次播出

在管理端选择「多智能体 · 自主直播」，打开直播叠加层，启动离线排练。模拟观众问「绕到补给站，还能剩几格？」。在「运行记录」查找同一追踪标识，能看到目标提议、后台计算以及消息回流。实际航线变化见「当前目标」和游戏状态。最终以「播出与约定」里的回执为准。离线排练按关键词走确定性策略，模型模式按结构化输出决定是否采取这些步骤。

| 步骤 | 实际行为 | 代码 |
| --- | --- | --- |
| 接入 | 入口最多暂存 64 条互动，同场同主体的相同弹幕在 300 毫秒内合并。过载时优先保留礼物。反射与路由分别执行 | [场景接入](../../../src/feina/plugins/scene.py) |
| 判定 | Social 可以同时发起改道提案和只读算路委托。Mind 批准后，Focus 在安全点确认可行性，当前版本才改变 | [角色策略](../../../src/feina/studio/streamer/roles.py) · [目标](../../../src/feina/studio/streamer/goals.py) |
| 计算 | 受理时记录目标、请求者地址、版本、期限和本次证据要求。算路在星图副本上完成，普通委托默认 45 秒。任务能追问、休眠、更新、到期或取消 | [委托](../../../src/feina/studio/streamer/tasks.py) · [星图规则](../../../src/feina/studio/streamer/stars.py) |
| 回流 | 若出发位置、局次或版本已改变，Social 丢弃旧路线估算。星图仍在进行时，最多重新委派一次 | [信箱](../../../src/feina/studio/streamer/mail.py) |
| 发言 | Social 保留一条自动待播候选。送播前重验场次、目标、播放器代次和绑定的世界版本。仅完整语音和主页面最后一段字幕确认可写入已说内容 | [播出](../../../src/feina/studio/streamer/speech.py) · [主叠加层](../../../web/overlay/index.js) |

## 场景装配和每轮预算

[官方插件](../../../src/feina/plugins/streamer.py) 通过 [ActivityFactories](../../../src/feina/contracts/brain.py) 注册工厂。[Team](../../../src/feina/studio/streamer/team.py) 为每个活动分配 `场次/槽位/实例` 地址，所有必需角色就绪后才放行。角色重启会更换实例地址。主角色工厂撤回会结束当前场次。撤回委托插件仅取消相应任务。关闭可选记忆来源会让旧上下文失效。

| 插件与工厂 | 工作方式 | 模型每轮步数 / 工具调用上限 | 记忆范围 |
| --- | --- | --- | --- |
| `streamer-mind` → `mind` | 开场、提案、受阻、结果和复查唤醒。进展正常时定时复查可以跳过推理。无变化时同一进度最多自动建议重试一次 | 4 / 4，当前无直接外部工具 | 人设、笔记、约定、最近 5 条经历与重复结果提示 |
| `streamer-social` → `social` | 处理互动、战报和委托结果，决定说话或沉默，支持只读询问 | 2 / 2 | 人设、笔记、约定、最近 6 条已确认台词、与本条弹幕对应的称呼 |
| `streamer-focus` → `pilot` | 默认一个可选游戏执行者。观察、最多写一次，再读回核实。停滞后通知 Mind | 4 / 4 | 本局最近 4 次观察、指定存档的地图提示和当前目标 |
| `streamer-task` → `research` | 按需创建，默认并行 2 项，全场最多 32 项未结束委托。普通成功结论要求有来源 | 8 / 12，每项最多 8 次请求 | 委托、补充信息和授权的观察结果 |
| `streamer-task` → `inquiry`、`route.compare` | 只读解释从 Focus 公开摘要复制，星图计算直接执行已知规则 | 询问 1 / 0，每分钟最多 6 项。算路 0 / 0 | 冻结的行动摘要或世界副本 |

[推理适配器](../../../src/feina/studio/streamer/reasoning.py) 为单轮建立独立 Harness 会话，不保留跨轮原始对话。默认每场 500 次请求，每分钟 60 次，最多并发 3 个。排队优先级依次为 Social、Focus、Mind、Task。统计包含请求量、工具调用量、部分输入输出字符数和最近 256 个请求的耗时 P95。字符数不能用来计算厂商账单。模型返回格式错误且未执行写操作时可尝试一次修正，会计入请求预算。

### 通信与恢复

- 直接信号适合短时互动。提案、接纳、决定和委托结果先写本机记录，信箱再按地址投递。处理正常返回后确认，未确认通知在本场有效期内重试。追踪标识可以串起同一事件的不同分支。任务键在发起实例范围内去重。等待补充时用问题 ID 与任务版本核对答案。
- [SQLite 日志](../../../src/feina/studio/streamer/journal.py) 由场景服务持有。已派发写操作获得持久锁，成功返回后释放。超时、异常退出或重启后仍未确认的操作需要人工核对。仅参数拒绝、权限拒绝和只读查询超时不会创建待确认写锁。发生调度异常后停止动作准入，需停止本场并排查。
- 正常下播会撤销待播、取消未完委托、删除本场信箱、任务与提案。异常退出后重启会撤销旧场次未完工作，不继承其工具授权。目标和播出元数据按一天清理，未结公开约定单独保留。本机数据目录只供一个工作台实例使用。
- `streamer-episodes`、`streamer-reflection`、`streamer-relations`、`streamer-map` 可分开停用。复盘依据重复结果计数生成建议。启用观众称呼记忆后，稳定身份按角色、平台和房间生成本机标识。管理端记忆列表不返回原始身份或内部标识。跨场调用范围及删除方法见[记忆管理](../../runtime.md#管理记忆)。

<a id="game"></a>
## 游戏接入约定

内置 `pilot` 使用结构化观察。MCP 的 `scan` 需要声明 `readOnlyHint`，返回的 `structuredContent` 至少要有整数或字符串 `revision` 和 `location`、`status`、`map`、`routes`、`energy` 中的一个字段。`world_id` 可提供外部局次标识。移动时如传入版本，须与刚观察的版本一致。建议游戏端像[本机 MCP 示例](../../../scripts/star_map.py)一样再次验证版本。只读声明需要可信任的提供者。

`won` 和 `lost` 用于核实胜负。`route.compare` 只识别内置 `stars` 地图。只提供屏幕图像、输入按键或不同胜负规则的游戏应提供自己的 Focus 或适配观察结果。重新启动 Focus 会更换本地活动地址，无法自动重置外部游戏存档。示例 MCP 服务每个进程提供一局。

<a id="extension"></a>
## 替换一类角色

以下示例可在仓库根目录的虚拟环境中运行。设置 `PYTHONPATH=src` 后执行代码。它装配真实工作台，使用临时目录，不监听网络。新的 Social 只在开场时提交一句台词，然后休眠。没有主叠加层时台词仅进入管理端记录。

```python
import asyncio
from pathlib import Path
from tempfile import TemporaryDirectory

from feina.contracts.activity import Next
from feina.contracts.brain import ActivityFactories, ActorPorts, Provider
from feina.hosting.build import assemble
from feina.kernel import Plugin


class Greeter:
    def __init__(self, port: ActorPorts):
        self.port = port
        self.opening = True

    async def step(self, mail):
        if self.opening:
            self.opening = False
            self.port.speak("今晚一起看星星。", "happy")
        return Next.wait()

    async def close(self):
        pass


class GreetingPlugin(Plugin):
    id = "example-greeting"
    requires = (ActivityFactories,)

    async def setup(self, ctx):
        catalog = ctx.require(ActivityFactories)
        provider = Provider("greeter", "social", Greeter, ("speech.offer",))
        ctx.dispose(catalog.register(provider))


async def main():
    ports = dict(control=9280, overlay=9281, portrait=9282)
    with TemporaryDirectory() as folder:
        async with assemble(Path.cwd(), Path(folder), ports) as app:
            await app.kernel.load(GreetingPlugin)
            director = app.studio.director
            await director.start(dict(preset="streamer", social_provider="greeter"))
            async with asyncio.timeout(3):
                while not director.snapshot()["lines"]:
                    await asyncio.sleep(0.01)
            print(director.snapshot()["lines"][-1]["text"])
            await app.kernel.unload("example-greeting")
            assert director.snapshot()["run"] is None


asyncio.run(main())
```

运行后会看到一行输出。示例已接入[文档回归](../../../tests/test_docs.py)。

```text
今晚一起看星星。
```

第三方工厂收到 `ActorPorts`。`discover` 返回活跃地址和能力，`ask` 查看允许范围内的摘要，`send` 只接受当前地址和受限消息类型。`propose`、`approve`、`activate`、`speak`、`complete` 按职责分配。委托只能完成自身工作。`decide` 在模型模式按该角色的范围执行。进程内插件需要信任，Python 回调没有系统级沙箱。示例只在当次装配加载，长期加入工作台可在[内置目录](../../../src/feina/hosting/catalog.py)登记插件。

## 验证与边界

两次本机压力排练均使用临时目录、实际活动调度和确定性星图，每 30 秒注入 500 条互动。第一轮用于开发验证，第二轮在加入调度故障处理与字幕排队后复测。局数为停止时已进入的局次，包含尚未完成的最后一局。

| 实跑秒数 | 局次 | 收到互动 | 重复合并 | 入口淘汰 | 异步任务峰值 | 模型请求 | 关闭后待投递 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 360.19 | 55 | 6500 | 5681 | 0 | 9 | 0 | 0 |
| 180.12 | 28 | 3500 | 3059 | 0 | 9 | 0 | 0 |

- [专项回归](../../../tests/test_streamer.py) 包含 C01 至 C16 相关场景、同一弹幕双路径追踪、真实本机 MCP 加模型替身、旧地址撤销、停用与重启、跨局记忆、人工暂停、长字幕与异常存储。虚拟计时测试将活动期限推进 120 次，每次一分钟，覆盖状态变化、加载、无进展、暂停、恢复和停止。数据库、网络和播放计时保持真实时间。
- [浏览器回归](../../../tests/check.cjs) 覆盖工作台启动、模型替身、目标变更、任务、主字幕确认、移动端宽度、经典预设与配置恢复。THA3 使用本机权重。持续排练和重跑命令见[开发与验收](../../development.md)。
- 正式预设支持单主播和一个游戏控制者。多个独立游戏控制者、跨进程总线、向量检索、复杂观众画像、嵌套委托、模型任意自然语言事实的自动核验都不在本版保证范围内。公开约定的履行与取消由操作员确认。自动语义判断仍依赖模型质量。
- 离线排练和本机替身可以验证流程与权限。真实云厂商费用、真实直播间互动质量、实际两小时连续直播和 OBS 合成效果需要独立验收。
