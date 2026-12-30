# ADR 005 · 插件选择和故障恢复

此决策已采纳。参见[依赖图](../architecture/overview.md)、[操作手册](../runtime.md)和[网关契约](../contracts/gateway.md)。

## 边界

[安装清单](../../src/feina/hosting/catalog.py)随源码发布。每个可替换实现必须保持插件 ID、服务键、必要依赖和配置声明一致。文件中只接受清单内的名字。当前 `live` 支持 `default` 和 `rehearsal`，其他插件仅有默认实现。运行环境和网关由宿主管理，管理页面不提供任意导入、上传或执行代码的入口。

`plugins.json` 保存启动偏好，`settings.json` 保存业务配置。分开存储使配置插件本身也能停用或重试。内核只增加初始停用登记和清理锁定标志。配置读取、依赖展示、故障修复、网页文案均由上层处理。

## 操作语义

管理操作先校验快照版本和插件选择，再原子替换偏好文件，最后执行生命周期变更。写盘失败时不动运行实例。启动失败时保留启动意愿和实际故障，操作员可以重试或明确停用。清理失败时拒绝重复启动。已提交的切换即使在浏览器断开后也会完成。一个数据目录应由一个进程独占，多窗口通过同一个管理服务串行写入启动意愿。执行中的变更保护受影响的依赖链，其他板块可以独立提交。

依赖丢失的插件进入等待，启动偏好保持原值。故障详情仅显示异常类别和排查提示。停用影响从声明的服务依赖推导，忽略已停用或已经在等待的下游。切换直播实现会结束现有场次。旧实例的队列和连接不迁移。

## 示例

在临时数据目录试验，先启动 `run.py --data var/rehearsal --base-port 9380`。以下 PowerShell 7 示例先读取最新状态，再停用 MCP。重新启用时应重新读取快照并将 `enabled` 改为 `$true`。

```powershell
$uri = 'http://127.0.0.1:9380/api/plugins'
$snapshot = Invoke-RestMethod -Uri $uri
$body = @{ revision = $snapshot.revision; enabled = $false } | ConvertTo-Json
$updated = Invoke-RestMethod -Uri "$uri/mcp" -Method Put -Body $body -ContentType 'application/json'
$updated.items | Where-Object id -EQ 'mcp' | Select-Object id, enabled, state, error
```

## 恢复与代价

正常启动会隔离单个业务插件的初始化失败，让网关继续提供修复入口。离线测试或需要快速失败的宿主可调用 `assemble(..., recover=False)` 检查业务启动异常。错误的插件文件进入最小运行模式，保持原文件不变。恢复前重新校验文件指纹，保留原始字节备份。业务配置能解析时只重置无效的已知分区。进程外同时写文件不在管理锁范围内，手工修改应先退出应用。

[管理测试](../../tests/test_plugin_management.py)覆盖磁盘故障、陈旧写入、切换中取消、失败锁定和配置修复。[浏览器回归](../../tests/browser.py)验证管理端可操作、输出端没有管理接口，以及两个已打开的窗口可以从损坏配置恢复。
