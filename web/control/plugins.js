import { $, el } from '/shared/net.js'
import { api, fill, notice } from './common.js'

const labels = {
  active: '运行中',
  waiting: '等待依赖',
  disabled: '已停用',
  failed: '有故障',
  starting: '启动中',
  stopping: '停止中',
}
const groups = [
  '直播互动',
  '模型与播出',
  '工具',
  '数字人',
  '智能体',
  '工作台',
  '宿主',
]
const status = (node, item) => {
  node.dataset.state = item.state
  node.textContent = labels[item.state]
  return node
}

// Draw the routes from rendered node centres so wrapping and zoom stay aligned.
function draw() {
  const graph = $('pluginGraph').getBoundingClientRect()
  if (!graph.width) return
  const wires = $('pluginWires')
  const center = $('mapFocus').getBoundingClientRect()
  wires.replaceChildren()
  for (const node of $('pluginGraph').querySelectorAll('button')) {
    const rect = node.getBoundingClientRect()
    const left = rect.left < center.left
    const x = (left ? rect.right : rect.left) - graph.left
    const y = rect.top + rect.height / 2 - graph.top
    const end = (left ? center.left : center.right) - graph.left
    const middle = (x + end) / 2
    const path = document.createElementNS(wires.namespaceURI, 'path')
    const top = center.top + center.height / 2 - graph.top
    path.setAttribute(
      'd',
      `M${x} ${y} C${middle} ${y} ${middle} ${top} ${end} ${top}`,
    )
    path.dataset.state = node.dataset.state
    wires.append(path)
  }
}

export function pluginDesk(go, changed) {
  let snapshot,
    selected,
    busy = false,
    sequence = 0,
    pending
  let items = new Map()
  const dialog = $('pluginConfirm')
  const names = (keys) => keys.map((id) => items.get(id).title).join('、')
  const current = () => items.get(selected)
  const locked = (item) =>
    busy || item.protected || item.blocked || !!snapshot.issue

  function choose(id, reveal = false) {
    selected = id
    if (reveal) {
      $('pluginSearch').value = ''
      $('pluginFilter').value = 'all'
      list()
    }
    $('pickPlugin').value = id
    for (const row of $('pluginList').querySelectorAll('button'))
      row.setAttribute('aria-pressed', String(row.dataset.plugin === id))
    detail()
    if (reveal) {
      const row = $('pluginList').querySelector('[aria-pressed="true"]')
      row?.scrollIntoView({ block: 'nearest' })
      $('pluginName').tabIndex = -1
      $('pluginName').focus({ preventScroll: true })
    }
  }

  function list() {
    const term = $('pluginSearch').value.trim().toLowerCase()
    const filter = $('pluginFilter').value
    const rows = [...items.values()].filter(
      (item) =>
        (filter === 'all' || item.state === filter) &&
        `${item.title} ${item.id} ${item.group}`.toLowerCase().includes(term),
    )
    if (rows.some((item) => item.id === term)) selected = term
    else if (!rows.some((item) => item.id === selected)) selected = rows[0]?.id
    const directory = $('pluginList'),
      picker = $('pickPlugin')
    const scroll = directory.scrollTop
    const focused = document.activeElement?.dataset.plugin
    directory.replaceChildren()
    picker.replaceChildren()
    picker.hidden = !rows.length
    $('pluginEmpty').hidden = !!rows.length
    $('pluginInfo').hidden = !rows.length
    for (const group of new Set([...groups, ...rows.map((row) => row.group)])) {
      const members = rows.filter((item) => item.group === group)
      if (!members.length) continue
      directory.append(el('h3', '', group))
      const options = document.createElement('optgroup')
      options.label = group
      picker.append(options)
      for (const item of members) {
        const button = el('button', 'pluginRow')
        button.dataset.plugin = item.id
        button.setAttribute('aria-pressed', String(item.id === selected))
        button.append(
          el('span', 'grow', item.title),
          status(el('span', 'pluginStatus'), item),
        )
        button.onclick = () => choose(item.id)
        directory.append(button)
        options.append(
          new Option(`${item.title} · ${labels[item.state]}`, item.id),
        )
        if (focused === item.id) button.focus({ preventScroll: true })
      }
    }
    directory.scrollTop = scroll
    if (selected) picker.value = selected
    detail()
    const row = directory.querySelector('[aria-pressed="true"]')
    if (row && row.offsetTop > directory.scrollTop + directory.clientHeight)
      directory.scrollTop = row.offsetTop - directory.clientHeight / 2
  }

  function graphColumn(id, keys) {
    const column = $(id)
    column.replaceChildren()
    if (!keys.length) column.append(el('span', 'muted', '无'))
    for (const key of keys) {
      const item = items.get(key)
      const node = el('button', 'mapNode', item.title)
      node.dataset.state = item.state
      node.dataset.target = key
      node.setAttribute('aria-label', `${item.title}，${labels[item.state]}`)
      node.title = `${item.title} · ${labels[item.state]}`
      node.onclick = () => choose(key, true)
      column.append(node)
    }
  }

  function detail() {
    const item = current()
    if (!item) return
    const toggle = $('togglePlugin')
    const retry = item.state === 'failed' && item.enabled && !item.blocked
    $('pluginName').textContent = item.title
    $('pluginId').textContent = item.id
    $('pluginDescription').textContent = item.description
    status($('pluginStatus'), item)
    toggle.hidden = item.protected
    $('pluginLock').hidden = !item.protected
    toggle.disabled = locked(item)
    toggle.textContent = busy
      ? '处理中…'
      : retry
        ? '重试启动'
        : item.enabled
          ? '停用插件'
          : '启用插件'
    toggle.classList.toggle('main', !item.enabled || retry)
    const issue = $('pluginProblem')
    issue.replaceChildren()
    if (item.blocked) {
      issue.textContent =
        '无法确认旧实例已退出。请先确认外部动作和连接状态，再重启工作台。'
    } else if (item.state === 'failed') {
      issue.textContent = `启动失败（${item.error}）。${item.id === 'configuration' ? '检查 settings.json 后重试。' : '检查本地资源和服务配置后重试。'}`
      const disable = el('button', 'flat', '停止自动启动')
      disable.disabled = locked(item)
      disable.onclick = () => confirmChange(false)
      issue.append(disable)
    } else if (item.state === 'waiting') {
      issue.textContent = `正在等待${names(item.missing)}。依赖恢复后将自动启动。`
    }
    issue.hidden = !issue.childNodes.length
    $('pluginVariants').hidden = Object.keys(item.choices).length < 2
    fill($('pluginVariant'), item.choices)
    $('pluginVariant').value = item.implementation
    $('pluginVariant').disabled = locked(item)
    $('applyVariant').disabled = true
    $('mapFocus').textContent = item.title
    $('mapFocus').dataset.state = item.state
    graphColumn('upstream', item.dependencies)
    graphColumn('downstream', item.dependents)
    $('pluginProvides').textContent =
      item.provides.join('、') || '向已有服务注册能力'
    $('pluginIntent').textContent = snapshot.issue
      ? '修复插件配置后恢复启动偏好'
      : item.protected
        ? '随工作台启动，保持管理入口可用'
        : item.enabled
          ? '随工作台启动，缺少依赖时自动等待'
          : '保持停用，直至手动启用'
    requestAnimationFrame(draw)
  }

  function render(next) {
    const first = !snapshot
    if (next.revision === snapshot?.revision) return
    snapshot = next
    items = new Map(next.items.map((item) => [item.id, item]))
    const failed = next.items.find((item) => item.state === 'failed')
    const online = next.items.filter((item) => item.state === 'active').length
    $('pluginCount').textContent = `${online} / ${items.size} 运行中`
    if (!selected || first)
      selected =
        failed?.id ||
        (next.issue || !items.get('configuration').enabled
          ? 'configuration'
          : 'tools')
    $('pluginRecovery').hidden = !next.issue && !next.repair
    if (next.issue || next.repair) {
      const keys = next.repair?.sections
      $('recoveryTitle').textContent = next.issue
        ? '插件配置无法载入'
        : '工作台设置无法载入'
      $('recoveryReason').textContent = next.issue
        ? `${next.issue}。已暂停业务插件，原文件保留在数据目录。`
        : keys
          ? `${keys.join('、')} 分区未通过校验。请修改文件后重试，或只重置异常分区。`
          : '无法读取 settings.json 的内容。可手动修正后重试，或备份并恢复默认设置。'
      $('repairPlugins').textContent = next.issue
        ? '恢复默认插件'
        : keys
          ? '重置异常分区'
          : '恢复默认设置'
    }
    const alert = next.issue || failed || !items.get('configuration').enabled
    $('pluginAlertText').textContent = next.issue
      ? '插件配置异常，部分功能不可用。'
      : failed
        ? `${failed.title}发生故障，请查看插件状态。`
        : '工作台配置已停用，部分功能不可用。'
    $('pluginAlert').hidden = !alert || !$('plugins').hidden
    $('pluginAlert').dataset.show = alert ? 'yes' : 'no'
    $('pluginFix').onclick = () => {
      go('plugins')
      choose(failed?.id || 'configuration', true)
    }
    list()
    return changed(next, first)
  }

  async function refresh() {
    if (busy || dialog.open) return
    const token = ++sequence
    const data = await api('plugins')
    if (token === sequence && !busy && !dialog.open) await render(data)
  }

  function ask(title, message, impact, action, request) {
    $('changeTitle').textContent = title
    $('changeDetail').textContent = message
    $('changeImpact').textContent = impact
    $('changeImpact').hidden = !impact
    $('confirmChange').textContent = action
    pending = request
    dialog.showModal()
  }

  function confirmChange(enabled, implementation) {
    const item = current(),
      revision = snapshot.revision
    const retry = enabled && item.state === 'failed'
    const label = implementation
      ? '切换实现'
      : retry
        ? '重试启动'
        : enabled
          ? '启用'
          : '停用'
    const text = implementation
      ? `将接入方式切换为「${item.choices[implementation]}」。${item.enabled ? '当前场次将结束，待播队列将清空。' : '插件将保持停用。'}`
      : enabled
        ? item.missing.length
          ? `等待${names(item.missing)}恢复后自动启动。`
          : '依赖此服务且已选择启用的插件也将自动启动。'
        : item.description
    const impact =
      !enabled && item.affected.length
        ? `同时暂停 ${item.affected.length} 项服务，包括${names(item.affected)}。${item.affected.includes('broadcast') ? '待播队列将清空。' : ''}${item.affected.includes('live') ? '当前场次将结束，待播队列将清空。' : ''}`
        : ''
    ask(
      `${label}「${item.title}」？`,
      `${text} 选择会保留到下次启动。`,
      impact,
      `确认${label}`,
      () =>
        api(`plugins/${item.id}`, { revision, enabled, implementation }, 'PUT'),
    )
  }

  $('repairPlugins').onclick = () => {
    const { issue, repair, revision } = snapshot
    const target = issue ? 'restore' : 'repair-settings'
    const detail = issue
      ? '将重新启用默认插件，MCP 会连接已保存的服务。'
      : repair.sections
        ? `将重置${repair.sections.join('、')}，保留其他分区。`
        : '将恢复所有工作台设置。无法解析的内容仅保留在备份中。'
    ask(
      `${$('repairPlugins').textContent}？`,
      detail,
      '原文件将备份到同一数据目录。',
      '备份并恢复',
      () => api('plugins/' + target, { revision }),
    )
  }
  $('confirmChange').onclick = async () => {
    dialog.close()
    busy = true
    sequence++
    $('repairPlugins').disabled = true
    detail()
    try {
      const next = await pending()
      busy = false
      if (
        next.items.some(
          (i) => i.id === selected && i.state !== current()?.state,
        )
      ) {
        $('pluginFilter').value = 'all'
      }
      await render(next)
      const failure = next.items.find((i) => i.state === 'failed')
      if (failure) notice(`${failure.title}出现故障，请查看详情`, true)
      else notice('插件设置已保存')
    } catch (error) {
      busy = false
      notice(error.message, true)
      await refresh().catch(() => {})
    } finally {
      busy = false
      $('repairPlugins').disabled = false
      detail()
    }
  }
  $('cancelChange').onclick = () => dialog.close()
  $('togglePlugin').onclick = () =>
    confirmChange(!current().enabled || current().state === 'failed')
  $('pluginVariant').onchange = () => {
    $('applyVariant').disabled =
      locked(current()) || $('pluginVariant').value === current().implementation
  }
  $('applyVariant').onclick = () =>
    confirmChange(current().enabled, $('pluginVariant').value)
  $('pluginSearch').oninput = list
  $('pluginFilter').onchange = list
  $('clearFilter').onclick = () => {
    $('pluginFilter').value = 'all'
    $('pluginSearch').value = ''
    list()
  }
  $('pickPlugin').onchange = () => choose($('pickPlugin').value)
  $('reloadPlugins').onclick = () =>
    refresh().catch((e) => notice(e.message, true))
  new ResizeObserver(draw).observe($('pluginGraph'))
  return { refresh }
}
