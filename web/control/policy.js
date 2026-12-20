import { $, el } from '/shared/net.js'
import { action, replaceIfCurrent, notice } from './common.js'

export function toolPolicy(refresh) {
  let settings,
    signature = ''
  const rule = (name) =>
    settings?.overrides[name] || { access: 'enabled', parallel: 1, seconds: 20 }
  const labels = {
    ok: '完成',
    busy: '繁忙',
    timeout: '超时',
    rejected: '拒绝',
    failed: '失败',
    cancelled: '取消',
  }
  function select() {
    const selected = rule($('tool').value)
    for (const k of ['access', 'parallel', 'seconds']) $(k).value = selected[k]
    $('globalLimit').value = settings?.limit ?? 8
    $('call').disabled = selected.access === 'disabled'
  }
  $('tool').addEventListener('change', select)
  $('applyPolicy').onclick = action(async () => {
    const key = $('tool').value
    if (!key || !settings) return
    const next = {
      access: $('access').value,
      parallel: +$('parallel').value,
      seconds: +$('seconds').value,
    }
    await replaceIfCurrent('tools', settings, {
      limit: +$('globalLimit').value,
      overrides: { ...settings.overrides, [key]: next },
    })
    await refresh()
    notice('调用策略已更新')
  })
  return ({ rules, recent, active }, tools) => {
    const next = JSON.stringify([rules, tools.map((t) => t.name)])
    if (next !== signature) {
      settings = rules
      signature = next
      select()
      const key = $('proposalTool').value
      const allowed = tools.filter((t) => rule(t.name).access === 'enabled')
      $('proposalTool').replaceChildren(
        new Option('不提供工具', ''),
        ...allowed.map((t) => new Option(t.name, t.name)),
      )
      if (allowed.some((t) => t.name === key)) $('proposalTool').value = key
    }
    $('running').textContent =
      `执行中 ${Object.values(active).reduce((a, b) => a + b, 0)} · 最近 ${recent.length} 次`
    $('audit').replaceChildren(
      ...recent.map((item) => {
        const line = el('li', 'line')
        const time = new Date(item.time).toLocaleTimeString('zh-CN', {
          hour12: false,
        })
        line.append(
          el('span', '', time),
          el('b', 'grow', item.name),
          el('span', '', labels[item.status]),
          el('span', '', item.duration_ms + ' ms'),
        )
        return line
      }),
    )
  }
}
