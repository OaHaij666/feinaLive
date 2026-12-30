import { $, el } from '/shared/net.js'
import { action, api } from './common.js'

const phases = {
  queued: '排队中',
  running: '调查中',
  sleeping: '等待唤醒',
  waiting_input: '等待答复',
  succeeded: '已交付',
  failed: '失败',
  expired: '过期',
  cancelled: '已取消',
  blocked: '受阻',
  planned: '计划中',
  public: '已公开',
  explain: '待解释',
  started: '播放中',
  played: '完整播放',
  caption_shown: '字幕已展示',
  caption_waiting: '等待播放器空闲',
  caption_pending: '等待字幕确认',
  partial: '部分播放',
  unknown: '未确认',
  withdrawn: '已撤回',
  active: '当前目标',
  done: '目标完成',
}
const settings = {
  mind_model: 'mindModel',
  task_model: 'taskModel',
  character_key: 'characterKey',
  episodes: 'episodeOpt',
  continuous: 'continuousOpt',
  world_key: 'worldKey',
  audience_memory: 'audienceOpt',
  max_requests: 'teamBudget',
  model_parallel: 'teamParallel',
  task_limit: 'workerCount',
  review_seconds: 'reviewDelay',
  requests_per_minute: 'minuteBudget',
}
const show = (x) => phases[x] || x
export function crewDesk(command) {
  let scene,
    prev,
    lastProviders,
    firstPage,
    extras = []
  const send = (op, data) => command('team', { run: scene.run, op, ...data })
  const names = {
    mind: 'Mind · 意图',
    social: 'Social · 交流',
    focus: 'Focus · 游戏',
  }
  const hints = {
    mind: '安排目标、复查进度与约定',
    social: '接话、解说和决定何时开口',
    focus: '观察游戏，独立决定下一步',
  }
  function button(label, fn) {
    const b = el('button', 'flat', label)
    b.type = 'button'
    b.onclick = action(fn)
    return b
  }
  function row(title, detail, ...actions) {
    const line = el('div', 'crewRow')
    line.append(el('b', '', title), el('span', 'grow', detail), ...actions)
    return line
  }
  function job(j) {
    const ids = { id: j.id, revision: j.revision, question_id: j.question_id }
    const actions = []
    if (['waiting_input', 'queued', 'running', 'sleeping'].includes(j.status)) {
      const ask = j.status === 'waiting_input'
      actions.push(
        button(ask ? '答复' : '修改', () => {
          const text = prompt(
            ask ? j.question : '调整任务目标',
            ask ? '' : j.goal,
          )?.trim()
          if (text) return send(ask ? 'answer' : 'update', { ...ids, text })
        }),
        button('取消', () => send('cancel', ids)),
      )
    }
    return row(
      show(j.status),
      [j.goal, j.question || j.result].filter(Boolean).join(' · '),
      ...actions,
    )
  }
  function memory(m) {
    return row(
      m.kind === 'address' ? '称呼' : m.kind === 'map' ? '地图' : '经历',
      m.value,
      button('修改', () => {
        const text = prompt('修改本机记忆', m.value)?.trim()
        firstPage = null
        if (text) return send('edit', { id: m.id, text })
      }),
      button('删除', () => {
        firstPage = null
        if (confirm('从本机删除这条记忆？'))
          return send(m.kind === 'address' ? 'forget' : 'delete', { id: m.id })
      }),
    )
  }
  $('proposeGoal').onclick = action(() => {
    const revision = scene.team.goal.revision
    const text = prompt('交给 Mind 评估的新目标', scene.team.goal.text)?.trim()
    if (text) return send('propose', { text, revision })
  })
  $('moreRecords').onclick = action(async () => {
    const run = scene.run,
      version = firstPage
    const page = await api(
      `activities/records?run=${encodeURIComponent(run)}&offset=${20 + extras.length}`,
    )
    if (scene.run !== run || version !== firstPage) return
    extras.push(...page.memories)
    $('records').append(...page.memories.map(memory))
    $('moreRecords').hidden = !page.more_records
  })
  let submission
  $('delegateForm').onsubmit = action(async () => {
    const input = $('taskGoal'),
      text = input.value.trim(),
      run = scene.run
    if (!text) return
    if (submission?.text !== text || submission.run !== run)
      submission = { text, run, key: crypto.randomUUID() }
    await send('delegate', { text, key: submission.key })
    submission = null
    if (input.value.trim() === text) input.value = ''
  })
  return {
    names,
    hints,
    pending(busy, s) {
      const available =
        !!s.team && s.streamer?.providers.task.includes(s.options.task_provider)
      $('delegateTask').disabled = busy || !available
      $('delegateStatus').textContent = busy
        ? '活动操作处理中，稍后可提交委托'
        : available
          ? ''
          : '当前任务执行器不可用'
    },
    options(isTeam, model, s) {
      $('teamSetup').hidden = $('teamLimits').hidden = !isTeam
      $('taskToolGroup').hidden = $('teamModels').hidden = !isTeam || !model
      const providers = s.streamer?.providers || {}
      const k = JSON.stringify([providers, s.run])
      if (lastProviders !== k) {
        lastProviders = k
        for (const role of ['mind', 'social', 'focus', 'task']) {
          const select = $(role + 'Provider')
          const last = s.options?.[role + '_provider'] || select.value
          const values = (providers[role] || []).filter(
            (id) => !['route.compare', 'inquiry'].includes(id),
          )
          select.replaceChildren(
            ...values.map(
              (id) =>
                new Option(
                  {
                    mind: '意图规划',
                    social: '实时交流',
                    pilot: '游戏控制',
                    research: '只读调查',
                  }[id] || id,
                  id,
                ),
            ),
          )
          if (!values.length) select.append(new Option('未启用', ''))
          if (values.includes(last)) select.value = last
        }
      }
    },
    load(o) {
      for (const [k, id] of Object.entries(settings)) {
        if ($(id).type === 'checkbox') $(id).checked = o[k]
        else $(id).value = o[k]
      }
    },
    settings(model, game, selected, s) {
      const values = {}
      for (const [k, id] of Object.entries(settings)) {
        const input = $(id)
        values[k] =
          input.type === 'checkbox'
            ? input.checked
            : input.type === 'number'
              ? input.valueAsNumber
              : input.value.trim()
      }
      for (const role of ['mind', 'social', 'focus', 'task'])
        values[role + '_provider'] = $(role + 'Provider').value
      values.read_tools =
        model && game
          ? selected('game').filter((n) => s.streamer.readonly.includes(n))
          : []
      values.continuous = game && values.continuous
      values.task_tools = model ? selected('task') : []
      return values
    },
    render(s) {
      scene = s
      const t = s.team
      $('mission').hidden = $('teamDesk').hidden = !t
      if (!t) {
        prev = null
        return
      }
      const key = JSON.stringify(t)
      if (key === prev) return
      prev = key
      $('goalStatus').textContent =
        `${show(t.goal.status)} · 第 ${t.round} 局${t.next_round ? ' · 准备下一局' : ''}`
      $('goalText').textContent = t.goal.text
      $('proposeGoal').disabled =
        !!t.proposal ||
        !t.agents.some((a) => a.slot === 'mind' && a.state === 'running')
      const w = t.world
      $('worldStatus').textContent = t.proposal
        ? '正在评估 · ' + t.proposal.text
        : w.location
          ? `${w.location}　剩余能量 ${w.energy ?? '—'}　进度 ${w.revision ?? '—'}`
          : ''
      $('usageStats').textContent =
        `已请求 ${Object.values(t.usage.requests).reduce((a, b) => a + b, 0)} / ${s.options.max_requests} 次　待处理 ${t.waiting} 条`
      $('jobs').replaceChildren(...t.tasks.map(job))
      $('promises').replaceChildren(
        ...t.commitments.map((c) =>
          row(
            show(c.status),
            c.text,
            button('已履行', () =>
              send('fulfilled', { id: c.id, revision: c.revision }),
            ),
            button('取消约定', () =>
              send('cancelled', { id: c.id, revision: c.revision }),
            ),
          ),
        ),
      )
      $('receipts').replaceChildren(
        ...t.speech.map((c) => row(show(c.phase), c.text)),
      )
      const version = JSON.stringify([s.run, t.memories, t.more_records])
      if (firstPage !== version) {
        firstPage = version
        extras = []
        $('moreRecords').hidden = !t.more_records
        $('records').replaceChildren(
          ...(t.memories.length
            ? t.memories.map(memory)
            : [el('p', '', '暂无跨场记忆')]),
        )
      }
      $('teamLog').replaceChildren(
        row(
          '互动',
          `收到 ${t.traffic.incoming} 条 · 合并 ${t.traffic.merged} 条 · 淘汰 ${t.traffic.dropped} 条`,
        ),
        ...(t.usage.p95_ms == null
          ? []
          : [
              row(
                '推理耗时',
                `最近请求 P95 为 ${t.usage.p95_ms} 毫秒 · ${t.usage.busy} 个执行中 · ${t.usage.waiting} 个排队`,
              ),
            ]),
        ...Object.entries(t.usage.requests).map(([role, count]) =>
          row(role, `${count} 次推理 · ${t.usage.tools[role] || 0} 次工具调用`),
        ),
        ...t.messages.map((m) =>
          row(m.role, `${m.event}　${m.detail}　${m.trace.slice(0, 10)}`),
        ),
      )
    },
  }
}
