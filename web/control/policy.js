import { $, el } from '/shared/net.js'
import { action, replaceIfCurrent, notice } from './common.js'

export function toolPolicy(refresh) {
  let settings,
    signature = '',
    baseline,
    available = false,
    callable = false
  const fields = ['access', 'parallel', 'seconds']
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
  const current = () => ({
    ...rule($('tool').value),
    limit: settings?.limit ?? 8,
  })
  const values = () => ({
    access: $('access').value,
    parallel: +$('parallel').value,
    seconds: +$('seconds').value,
    limit: +$('globalLimit').value,
  })
  const equal = (a, b) =>
    !!a && fields.every((k) => a[k] === b[k]) && a.limit === b.limit
  function select() {
    baseline = current()
    for (const k of fields) $(k).value = baseline[k]
    $('globalLimit').value = baseline.limit
  }
  function controls() {
    const conflict = available && !equal(baseline, current())
    $('policyChange').hidden = !conflict
    $('policyChange').textContent =
      '此工具的已保存策略或全局上限已变化。请复制草稿，再载入当前策略。'
    $('reloadPolicy').hidden = !conflict
    $('applyPolicy').disabled = !available || conflict
    $('call').disabled =
      !callable || conflict || current().access === 'disabled'
  }
  $('tool').addEventListener('change', () => {
    available =
      !!$('tool').value && !$('tool').selectedOptions[0]?.dataset.removed
    select()
    controls()
  })
  $('reloadPolicy').onclick = () => {
    select()
    controls()
  }
  $('applyPolicy').onclick = action(async () => {
    const key = $('tool').value
    if (!available || !settings || !equal(baseline, current())) return
    const { limit, ...next } = values()
    try {
      const saved = await replaceIfCurrent('tools', settings, {
        limit,
        overrides: { ...settings.overrides, [key]: next },
      })
      settings = saved
      if ($('tool').value === key) baseline = current()
      controls()
    } catch (error) {
      if (error.current) {
        settings = error.current
        controls()
      }
      throw error
    }
    await refresh()
    notice('调用策略已更新')
  })
  const update = ({ rules, recent, active }, tools) => {
    const key = $('tool').value
    available = tools.some((t) => t.name === key)
    const dirty = baseline && !equal(baseline, values())
    settings = rules
    if (!baseline || (available && !dirty && !equal(baseline, current())))
      select()
    controls()
    const next = JSON.stringify([rules, tools.map((t) => t.name)])
    if (next !== signature) {
      signature = next
      const proposal = $('proposalTool').value
      const allowed = tools.filter((t) => rule(t.name).access === 'enabled')
      $('proposalTool').replaceChildren(
        new Option('不提供工具', ''),
        ...allowed.map((t) => new Option(t.name, t.name)),
      )
      if (allowed.some((t) => t.name === proposal))
        $('proposalTool').value = proposal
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
  update.allowCall = (value) => {
    callable = value
    controls()
  }
  return update
}
