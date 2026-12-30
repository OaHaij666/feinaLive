import { $, el } from '/shared/net.js'
import { crewDesk } from './crew.js'
import { api, action, notice } from './common.js'

const labels = {
  mind: '意图',
  social: '交流',
  focus: '游戏',
  task: '委托',
  host: '主播',
  game: '游戏',
  avatar: '表演',
}
const states = {
  running: '运行中',
  paused: '已暂停',
  finished: '已完成',
  failed: '失败',
  stopped: '已停止',
}
const reasons = {
  PermissionError: '模型提议了未授权的工具',
  UnknownOutcome: '工具结果未知，请先核对外部状态',
  BudgetExceeded: '单轮推理或工具次数达到上限',
  ValidationError: '模型返回的内容不符合角色格式',
  HTTPStatusError: '模型服务拒绝请求，请检查配置',
  ValueError: '模型回复或工具结果无效，请检查配置',
}
const selected = (role) =>
  [...$(role + 'Tools').querySelectorAll('input:checked')].map((n) => n.value)

export function activityDesk() {
  let scene = {},
    note,
    pending = false,
    revision = 0,
    lastTools,
    lastCards,
    lastLines,
    lastLocks,
    lastRun
  const crew = crewDesk(command)
  const team = () => $('activityPreset').value === 'streamer'
  const memory = $('activityMemory')
  async function readNotes() {
    const saved = await api('activities/memory')
    note = saved
    $('noteCharacter').textContent = note.character
    memory.value = note.notes
    $('saveMemory').disabled = false
  }
  $('reloadNote').onclick = action(readNotes)
  $('saveMemory').onclick = action(async () => {
    note = await api('activities/memory', {
      character: note.character,
      expected: note.notes,
      notes: memory.value.trim(),
    })
    memory.value = note.notes
    notice('角色笔记已保存')
  })
  function options() {
    const model = $('activityMode').value === 'model',
      game = $('activityGame').checked
    crew.options(team(), model, scene)
    crew.pending(pending, scene)
    $('activityModeHint').textContent =
      team() && !model
        ? '离线模拟星图。向交流角色发送「绕去补给站」即可体验改道与后台计算。'
        : model
          ? '使用当前语言模型，会消耗模型额度。仅勾选可信工具。'
          : '用预设台词和模拟战报排练，无需语言模型。'
    $('activityPermissions').hidden = !model
    $('gameGoalLabel').hidden = !game || (!model && !team())
    $('gameToolGroup').hidden = !game
    $('gameDelay').disabled = !game
    $('scopeCount').textContent =
      selected('host').length +
      (game ? selected('game').length : 0) +
      (team() ? selected('task').length : 0) +
      ' 项'
    let warning = scene.error || ''
    if (team() && !scene.streamer) warning = '请先启用多智能体直播插件。'
    else if (
      team() &&
      (!$('mindProvider').value ||
        !$('socialProvider').value ||
        (game && !$('focusProvider').value))
    )
      warning = '请先启用所需角色插件。'
    else if (!team() && !scene.roles?.includes('host'))
      warning = '请在插件管理中启用主播活动及其依赖。'
    else if (!team() && game && !scene.roles.includes('game') && !scene.run)
      warning = '游戏插件已停用。取消勾选后可单独启动主播。'
    else if (!scene.run && model && !scene.model)
      warning = '请在服务与角色中配置语言模型，并启用场景模型桥。'
    else if (!scene.run && model && game && !selected('game').length)
      warning = '请在授权工具中选择游戏工具，或先单独启动主播。'
    else if (
      !scene.run &&
      team() &&
      model &&
      game &&
      !selected('game').some((name) => scene.streamer?.readonly.includes(name))
    )
      warning = '请为游戏勾选一个带「只读」标记的观察工具。'
    else if (!scene.run && $('activitySpeak').checked && !scene.speech)
      warning = '语音播报需要打开直播页并启用播报队列。'
    $('activityWarning').hidden = !warning
    $('activityWarning').textContent = warning
    $('activityStart').disabled =
      !!scene.run || pending || !!warning || (model && !!scene.blocked?.length)
    $('activityStop').disabled = pending || !scene.run
  }
  $('activityOptions').onchange = () => {
    options()
    cards()
  }
  $('activityMode').onchange = () => {
    $('continuousOpt').checked = $('activityMode').value === 'rehearsal'
  }
  $('activityPreset').onchange = () => {
    $('activityTurns').value = team() ? 3000 : 30
    lastTools = null
    scopes()
  }
  async function command(path, data) {
    if (pending) throw Error('上一项活动操作尚未完成，请稍后重试')
    pending = true
    revision++
    options()
    try {
      render(await api('activities/' + path, data))
    } finally {
      pending = false
      revision++
      options()
    }
  }
  $('activityForm').onsubmit = action(async () => {
    const model = $('activityMode').value === 'model',
      game = $('activityGame').checked
    await command('start', {
      preset: $('activityPreset').value,
      ...(team() ? crew.settings(model, game, selected, scene) : {}),
      mode: $('activityMode').value,
      game,
      speak: $('activitySpeak').checked,
      goal:
        $('activityGoal').value.trim() || '观察局面，自己选择策略并推进游戏。',
      host_model: model ? $('hostModel').value.trim() : '',
      game_model: model && game ? $('gameModel').value.trim() : '',
      host_tools: model ? selected('host') : [],
      game_tools: model && game ? selected('game') : [],
      turns: $('activityTurns').valueAsNumber,
      game_seconds: $('gameDelay').valueAsNumber,
      idle_seconds: $('hostDelay').valueAsNumber,
    })
  })
  $('activityStop').onclick = action(() => command('stop', { run: scene.run }))
  $('activitySend').onsubmit = action(async () => {
    const text = $('activityMessage').value.trim()
    if (!text || !scene.run || pending) return
    await command('message', {
      run: scene.run,
      target: $('activityTarget').value,
      text,
    })
    $('activityMessage').value = ''
    notice('提示已投递')
  })
  function scopes() {
    const names = scene.tools || [],
      key = JSON.stringify([names, scene.run, team(), scene.streamer?.readonly])
    if (key === lastTools) return
    lastTools = key
    for (const role of ['host', 'game', 'task']) {
      const checked = new Set(
        scene.options?.[role + '_tools'] ?? selected(role),
      )
      const root = $(role + 'Tools')
      root.replaceChildren()
      const available = role === 'task' ? scene.streamer?.readonly || [] : names
      if (!available.length) root.append(el('p', '', '暂无可用工具'))
      for (const name of available) {
        const item = el('label', 'toolCheck'),
          input = el('input', '')
        input.type = 'checkbox'
        input.value = name
        input.checked = checked.has(name)
        item.append(
          input,
          document.createTextNode(
            name +
              (team() && scene.streamer?.readonly.includes(name)
                ? ' · 只读'
                : ''),
          ),
        )
        root.append(item)
      }
    }
  }
  function cards() {
    const id = scene.run,
      activities = scene.activities || {},
      key = JSON.stringify([
        activities,
        team(),
        id,
        scene.blocked,
        $('activityGame').checked,
      ])
    if (key === lastCards) return
    lastCards = key
    const root = $('activityCards')
    root.replaceChildren()
    const roles = team() ? ['social', 'mind', 'focus'] : ['host', 'game']
    for (const role of roles) {
      const item = activities[role]
      if (
        !item &&
        ['focus', 'game'].includes(role) &&
        (id || !$('activityGame').checked)
      )
        continue
      const card = el('section', 'activityCard')
      card.dataset.role = role
      const state = item?.state || 'stopped'
      card.dataset.state = state
      const count = item?.used || 0,
        exhausted = count >= scene.options?.turns
      let label = id ? (item?.busy ? '处理中' : states[state]) : '待命'
      if (exhausted && state === 'finished') label = '轮数已满'
      const details = el('div', 'grow')
      details.append(
        el(
          'strong',
          '',
          team() ? crew.names[role] : role === 'host' ? '主播互动' : '游戏活动',
        ),
        el('span', '', label),
      )
      details.append(
        el(
          'p',
          '',
          item
            ? `已用 ${count} / ${scene.options.turns} 轮${item.pending ? '　待处理 ' + item.pending + ' 条' : ''}`
            : team()
              ? crew.hints[role]
              : role === 'host'
                ? '根据弹幕和战报决定是否开口'
                : '独立推进游戏，向主播报告进展',
        ),
      )
      card.append(el('div', 'actorIcon'), details)
      if (item) {
        const buttons = el('div', 'line')
        function add(text, op) {
          const button = el('button', '', text)
          button.dataset.op = op
          button.onclick = action(() =>
            command('control', { run: id, target: role, action: op }),
          )
          buttons.append(button)
        }
        if (state === 'running') add('暂停', 'pause')
        if (state === 'paused' && !exhausted) add('恢复', 'resume')
        if (['running', 'paused'].includes(state)) add('停止', 'stop')
        else if (!exhausted && !scene.blocked.length) add('再启动', 'start')
        card.append(buttons)
        if (item.error)
          card.append(
            el(
              'p',
              'activityError',
              reasons[item.error] ||
                `活动中断（${item.error}），请检查插件和服务。`,
            ),
          )
      }
      root.append(card)
    }
    const target = $('activityTarget')
    const old = target.value
    target.replaceChildren(
      ...roles.map((role) => new Option(labels[role], role)),
    )
    if (roles.includes(old)) target.value = old
    for (const option of target.options)
      option.disabled = !['running', 'paused'].includes(
        activities[option.value]?.state,
      )
    if (!target.value || target.selectedOptions[0]?.disabled)
      target.value = [...target.options].find((o) => !o.disabled)?.value || ''
    for (const node of $('activitySend').elements)
      node.disabled = !id || !target.value
  }
  function transcript() {
    const lines = scene.lines || [],
      key = JSON.stringify(lines)
    if (key === lastLines) return
    lastLines = key
    $('activityLineCount').textContent = lines.length
      ? `最近 ${lines.length} 条`
      : ''
    $('activityEmpty').hidden = !!lines.length
    $('activityEmpty').querySelector('b').textContent = scene.run
      ? '等待第一条消息'
      : `等${scene.character || '主播'}开场`
    $('activityEmpty').querySelector('p').textContent = scene.run
      ? '主播可以选择暂时保持沉默。'
      : '启动离线排练，跟着飞船寻找星图。'
    const feed = $('activityLines')
    feed.hidden = !lines.length
    feed.replaceChildren(
      ...lines
        .slice()
        .reverse()
        .map((item) => {
          const li = el('li', item.source)
          li.append(
            el(
              'strong',
              '',
              ['host', 'social'].includes(item.source) ? '台词' : '战报',
            ),
            el('span', '', item.text),
          )
          return li
        }),
    )
    feed.scrollTop = 0
  }
  function render(next) {
    scene = next
    $('notebook').hidden = scene.memory === false
    const active = !!scene.run
    if (lastRun !== scene.run) {
      lastRun = scene.run
      if (active) {
        const o = scene.options
        $('activityPreset').value = o.preset
        $('activityMode').value = o.mode
        if (team()) crew.load(o)
        $('activityGame').checked = o.game
        $('activitySpeak').checked = o.speak
        $('activityGoal').value = o.goal
        $('hostModel').value = o.host_model
        $('gameModel').value = o.game_model
        $('activityTurns').value = o.turns
        $('gameDelay').value = o.game_seconds
        $('hostDelay').value = o.idle_seconds
      }
      lastLines = null
    }
    $('activityOptions').disabled = active
    $('activityStart').hidden = active
    $('activityStop').hidden = !active
    const list = Object.values(scene.activities || {})
    const label = list.some((i) => i.state === 'failed')
      ? '活动异常'
      : list.some((i) => i.state === 'running')
        ? '运行中'
        : list.some((i) => i.state === 'paused')
          ? '已暂停'
          : '本场已结束'
    $('activityState').textContent = active ? label : '未启动'
    $('activityState').classList.toggle('on', active && label === '运行中')
    const locks = scene.blocked || [],
      key = JSON.stringify(locks)
    if (key !== lastLocks) {
      lastLocks = key
      $('actionLocks').hidden = !locks.length
      $('actionLocks').replaceChildren(
        ...locks.map((resource) => {
          const row = el('div', 'line wrap'),
            title = labels[resource] || resource
          const confirm = el('button', '', '已核对，解除锁定')
          confirm.type = 'button'
          confirm.onclick = action(() => command('confirm', { resource }))
          row.append(
            el('span', 'grow', `${title}操作结果未知，请先检查外部状态。`),
            confirm,
          )
          return row
        }),
      )
    }
    scopes()
    options()
    cards()
    transcript()
    crew.render(scene)
  }
  $('activityGame').addEventListener('change', cards)
  return {
    open() {
      if (scene.memory !== false && (!note || note.notes === memory.value))
        readNotes().catch((e) => notice(e.message, true))
    },
    begin() {
      return revision
    },
    update(s, token) {
      if (pending || token !== revision) return
      $('activityRoom').textContent = s.session?.room || '未连接直播间'
      render(s.scene || {})
    },
  }
}
