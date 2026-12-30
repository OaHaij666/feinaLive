import { activityDesk } from './activities.js'
import { pluginDesk } from './plugins.js'
import { toolPolicy } from './policy.js'
import { inspector } from './inspector.js'
import { $, el, connect } from '/shared/net.js'
import { canvas } from '/shared/canvas.js'
import { row, resolveLayout, widgetEntries } from '/shared/widgets.js'
import { api, action, fill, replaceIfCurrent, notice, icons } from './common.js'
import { showQueue } from './queue.js'
import { setup, showMcpApplication } from './settings.js'
icons()
let current,
  published,
  tools = [],
  livePlatforms = [],
  session,
  mediaURL = '',
  phase = 'idle',
  list = '',
  driverChoices = '',
  preview,
  previewToken = 0,
  connected = false
const screenCount = (n) =>
  ($('screens').textContent = n ? `已连接 ${n} 个直播页` : '直播页未连接')
$('monitor').onload = () => {
  if (mediaURL && $('sound').hidden && $('monitor').hasAttribute('src'))
    $('monitor').contentWindow.postMessage(
      'pause-preview',
      new URL(mediaURL).origin,
    )
}
const pages = [...document.querySelectorAll('[data-page]')].map(
  (btn) => btn.dataset.page,
)
const introductions = {
  plugins: '查看插件依赖，调整直播时启用的功能。',
  sound: '预览表情与动作，调整声音和独立画面输出。',
  tools: '调试工具、连接 MCP 服务，管理观众可以点播的歌曲。',
  settings: '设定主播的说话风格，连接语言模型和语音服务。',
  activities: '让主播边玩边聊，随时调整游戏与互动节奏。',
}
function go(page) {
  const studio = page === 'studio'
  for (const key of ['join', 'roomTitle', 'session']) $(key).hidden = !studio
  $('pluginAlert').hidden =
    page === 'plugins' || $('pluginAlert').dataset.show !== 'yes'
  if (page === 'activities') director.open()
  if (page === 'plugins')
    manager.refresh().catch((error) => notice(error.message, true))
  $('intro').hidden = studio
  $('intro').textContent = introductions[page] || ''
  document.querySelector('.banner').classList.toggle('compact', !studio)
  for (const button of document.querySelectorAll('[data-page]')) {
    const on = button.dataset.page === page
    button.setAttribute('aria-pressed', on)
    $(button.dataset.page).hidden = !on
    if (on) {
      $('title').textContent = button.textContent.trim()
      document.title = `FeinaLive · ${$('title').textContent}`
    }
  }
  if (page === 'sound' && mediaURL && !$('monitor').hasAttribute('src'))
    $('monitor').src = mediaURL
  else if (page !== 'sound' && $('monitor').hasAttribute('src'))
    $('monitor').contentWindow.postMessage(
      'pause-preview',
      new URL(mediaURL).origin,
    )
  else if (page === 'sound' && mediaURL)
    $('monitor').contentWindow.postMessage(
      'resume-preview',
      new URL(mediaURL).origin,
    )
  if (location.hash !== `#${page}`) location.hash = page
  window.scrollTo(0, 0)
}
for (const b of document.querySelectorAll('[data-page]'))
  b.onclick = () => go(b.dataset.page)
window.addEventListener('hashchange', () => {
  const page = location.hash.slice(1)
  if (pages.includes(page) && $(page).hidden) go(page)
})
function edited() {
  const layout = stage.snapshot()
  properties.refresh()
  $('save').disabled = JSON.stringify(layout) === current
  $('save').textContent = $('save').disabled ? '已保存' : '保存布局'
  $('undo').hidden = $('save').disabled
  for (const b of $('palette').children) {
    b.disabled = stage.has(b.dataset.add) || layout.items.length >= 64
    b.title = stage.has(b.dataset.add)
      ? '已添加，在画布上移除'
      : b.disabled
        ? '已达到组件数量上限'
        : '添加到画布'
  }
}
const stage = canvas($('stage'), edited, (key) => properties.select(key))
const properties = inspector(stage, edited)
for (const [k, { label: name, icon: path }] of widgetEntries()) {
  const b = el('button', '', name)
  const icon = el('i', '')
  icon.innerHTML = `<svg viewBox="0 0 24 24" aria-hidden="true"><path d="${path ?? ''}"/></svg>`
  b.prepend(icon)
  b.dataset.add = k
  b.disabled = true
  b.onclick = () => stage.add(k)
  $('palette').append(b)
}
function syncLayout(layout) {
  if (
    !current ||
    ($('save').disabled && JSON.stringify(published) !== JSON.stringify(layout))
  )
    load(layout)
}
function load(initial) {
  published = initial
  const layout = resolveLayout(structuredClone(initial))
  current = JSON.stringify(layout)
  stage.render(layout)
  $('theme').value = layout.theme
  edited()
}
function previewScene(on) {
  $('scene').setAttribute('aria-pressed', String(on))
  $('stage').parentElement.classList.toggle('scenic', on)
  $('sceneHint').textContent = on
    ? '试景背景仅在这里显示，OBS 中保持透明。'
    : '棋盘格代表透明区域。'
}
$('scene').onclick = () =>
  previewScene($('scene').getAttribute('aria-pressed') !== 'true')
function countText() {
  $('length').textContent = `${$('script').value.length} / 800`
}
$('script').addEventListener('input', countText)
countText()
$('undo').onclick = () => load(published)
$('theme').onchange = () => {
  stage.render({ ...stage.snapshot(), theme: $('theme').value })
  edited()
}
$('save').onclick = action(async () => {
  const sent = JSON.stringify(stage.snapshot())
  try {
    published = await replaceIfCurrent('layout', published, JSON.parse(sent))
  } catch (error) {
    if (!error.current) throw error
    published = error.current
    current = JSON.stringify(resolveLayout(published))
    edited()
    if (!$('save').disabled)
      throw Error('直播布局已变更。可撤销以载入新版，或再次保存覆盖。')
  }
  current = JSON.stringify(resolveLayout(published))
  if (sent === JSON.stringify(stage.snapshot()))
    stage.render(JSON.parse(current))
  edited()
  notice('布局已同步到直播页')
})
function feed(data) {
  session = data
  stage.update(data)
  const room = data.room
  if (room && $('room').dataset.session !== room.id) {
    $('platform').value = room.platform
    $('room').value = room.room
    $('room').dataset.session = room.id
  }
  $('roomTitle').classList.toggle('connected', !!room)
  $('roomTitle').textContent = room
    ? room.room + ' · ' + room.status
    : '未连接直播间'
  $('session').textContent = room
    ? `${room.label} · 场次 ${room.id.slice(0, 8)}`
    : '选择平台连接直播间，或在模拟房间里排练。'
  $('joinButton').textContent = room ? '切换房间' : '连接房间'
  $('leave').hidden = !room
  $('emit').disabled = !connected || room?.mode !== 'local'
  $('count').textContent = Object.values(data.counts).reduce((a, b) => a + b, 0)
  $('feed').replaceChildren(...[...data.history].reverse().map(row))
  $('empty').hidden = !!data.history.length
  $('emptyHint').textContent = room
    ? '等待观众互动'
    : '连接模拟房间，试着发送一条弹幕'
}
$('platform').onchange = () => {
  $('room').value =
    livePlatforms.find((p) => p.id === $('platform').value)?.default_room || ''
  $('room').placeholder = '房间号'
}
$('join').onsubmit = action(async () =>
  api('room', { room: $('room').value, platform: $('platform').value }),
)
$('leave').onclick = action(async () =>
  api('room/' + session.room.id, null, 'DELETE'),
)
$('send').onsubmit = action(async () => {
  await api(`room/${session.room.id}/events`, {
    user: $('user').value,
    kind: $('kind').value,
    text: $('message').value,
  })
  $('message').value = ''
})
$('clear').onclick = () => {
  if (session) feed({ ...session, history: [], counts: {} })
}
function playback(body) {
  phase = body.phase
  $('phase').textContent = {
    idle: '空闲',
    playing: '播出中',
    loading: '加载中',
    paused: '已暂停',
    failed: '播放失败',
  }[phase]
  $('phase').classList.toggle('on', phase === 'playing')
  $('pause').disabled = !['paused', 'playing'].includes(phase)
  $('pause').textContent = phase === 'paused' ? '继续' : '暂停'
  $('pause').classList.toggle('resume', phase === 'paused')
  $('volume').value = body.volume
  $('volume').dispatchEvent(new Event('input'))
}
$('preview').onclick = action(async () => {
  const token = ++previewToken
  const blob = await api('preview', { text: $('script').value })
  if (token !== previewToken) return
  if (preview) URL.revokeObjectURL(preview)
  preview = URL.createObjectURL(blob)
  $('sample').src = preview
  $('sample').hidden = false
  try {
    await $('sample').play()
  } catch (e) {
    if (e.name !== 'AbortError') throw e
  }
})
$('speak').onsubmit = action(async (event) => {
  previewToken++
  $('sample').pause()
  const endpoint = event.submitter === $('enqueue') ? 'queue' : 'say'
  await api(endpoint, { text: $('script').value, mood: $('mood').value })
})
$('pause').onclick = action(async () =>
  api('control', { action: phase === 'paused' ? 'resume' : 'pause' }),
)
$('stop').onclick = action(async () => {
  previewToken++
  $('sample').pause()
  return api('control', { action: 'stop' })
})
let argsSchema
const selectedTool = () => tools.find((t) => t.name === $('tool').value)
function args() {
  const t = selectedTool()
  argsSchema = JSON.stringify(t?.schema)
  $('args').value = JSON.stringify(
    Object.fromEntries(
      Object.entries(t?.schema.properties || {}).map(([key, value]) => [
        key,
        value.default ??
          value.enum?.[0] ??
          (value.type === 'integer' ? 30 : ''),
      ]),
    ),
    null,
    2,
  )
}
function updateTool() {
  const t = selectedTool()
  const removed = $('tool').value && !t
  const changed = t && JSON.stringify(t.schema) !== argsSchema
  $('toolDesc').textContent = t?.description || ''
  $('toolChange').hidden = !removed && !changed
  $('toolChange').textContent = removed
    ? '当前工具已移除。参数草稿仍可复制，请选择其他工具。'
    : '参数结构已变化。请保留所需草稿，再载入新模板。'
  $('reloadArgs').hidden = !changed
  showPolicy.allowCall(!!t && !changed)
}
$('tool').onchange = $('reloadArgs').onclick = () => {
  args()
  updateTool()
}
$('call').onclick = action(async () => {
  const { result } = await api(
    'invoke/' + encodeURIComponent($('tool').value),
    { arguments: JSON.parse($('args').value) },
  )
  $('result').textContent = JSON.stringify(result, null, 2)
})
function tracks(items) {
  if (list === JSON.stringify(items)) return
  list = JSON.stringify(items)
  $('tracks').replaceChildren()
  for (const t of items) {
    const track = el('div', 'line')
    const play = el('button', '', '点播'),
      remove = el('button', 'flat', '移除')
    play.onclick = action(async () => {
      await api('invoke/ui.music.request', { arguments: { title: t.name } })
      notice('已点播 ' + t.name)
    })
    remove.onclick = action(async () => {
      if (confirm(`从本地曲库移除「${t.name}」？`))
        tracks(await api('tracks/' + t.id, null, 'DELETE'))
    })
    track.append(el('span', 'grow', t.name), play, remove)
    $('tracks').append(track)
  }
}
$('upload').onsubmit = action(async () => {
  const data = new FormData()
  data.set('file', $('file').files[0])
  tracks(await api('tracks', data))
  $('file').value = ''
})
const director = activityDesk()
const showPolicy = toolPolicy(refresh)
async function refresh() {
  const stamp = director.begin()
  const s = await api('state')
  director.update(s, stamp)
  screenCount(s.screens)
  if (JSON.stringify(s.live_platforms) !== JSON.stringify(livePlatforms)) {
    const selected = $('platform').value
    livePlatforms = s.live_platforms
    fill(
      $('platform'),
      Object.fromEntries(livePlatforms.map((p) => [p.id, p.label])),
    )
    if (livePlatforms.some((p) => p.id === selected))
      $('platform').value = selected
    else if (
      s.session &&
      livePlatforms.some((p) => p.id === s.session.platform)
    ) {
      $('platform').value = s.session.platform
      $('room').value = s.session.room
    } else $('platform').onchange()
  }
  $('platform').disabled = $('joinButton').disabled = !livePlatforms.length
  if (!livePlatforms.length) $('roomTitle').textContent = '直播接入已停用'
  else if (!s.session) $('roomTitle').textContent = '未连接直播间'
  mediaURL = `http://${location.hostname}:${s.ports.portrait}/`
  stage.portrait(mediaURL)
  properties.sources(s.game_sources)
  $('portrait').href = $('avatarURL').value = mediaURL
  $('screen').href = $('overlayURL').value =
    `http://${location.hostname}:${s.ports.overlay}/`
  const drivers = JSON.stringify(s.avatar.drivers)
  if (drivers !== driverChoices) {
    driverChoices = drivers
    const chosen = $('driver').value || s.avatar.configured
    fill($('driver'), s.avatar.drivers)
    if (Object.hasOwn(s.avatar.drivers, chosen)) $('driver').value = chosen
  }
  $('device').textContent =
    s.avatar.error ||
    `${s.avatar.device || '等待渲染'} · ${s.avatar.viewers} 个画面连接`
  $('renderMetrics').textContent =
    `渲染中位 ${s.avatar.render_ms ?? '—'} ms · 缓存命中 ${s.avatar.cache_hits} · 替换未消费帧 ${s.avatar.replaced}`
  showMcpApplication(s.settings_application?.mcp)
  $('servers').textContent = Object.entries(s.mcp)
    .map((pair) => pair.join('　'))
    .join('\n')
  tracks(s.tracks)
  if (JSON.stringify(s.tools) !== JSON.stringify(tools)) {
    const key = $('tool').value
    tools = s.tools
    fill($('tool'), Object.fromEntries(tools.map((t) => [t.name, t.name])))
    if (key && !tools.some((t) => t.name === key)) {
      const removed = new Option(key + '（已移除）', key)
      removed.dataset.removed = 'true'
      $('tool').add(removed, 0)
    }
    if (key) $('tool').value = key
    else args()
  }
  showPolicy(s.execution, tools)
  updateTool()
}
let screensOnline = true
function status(value) {
  connected = value
  $('online').textContent = value
    ? '本机已连接'
    : screensOnline
      ? '正在重连'
      : '页面连接已停用'
  $('online').classList.toggle('ok', value)
  if (!value) $('emit').disabled = true
}
const connection = connect(
  ({ type, body }) => {
    switch (type) {
      case 'init':
        stage.portrait(`http://${location.hostname}:${body.portrait_port}/`)
        status(true)
        syncLayout(body.layout)
        for (const [kind, value] of Object.entries(body.values))
          stage.mirror({ kind, value })
        feed(body.session)
        playback(body.playback)
        screenCount(body.screens)
        break
      case 'layout':
        if ($('save').disabled) load(body)
        break
      case 'session':
        feed(body)
        break
      case 'event':
        if (body.item.session === session?.room?.id)
          feed({
            ...session,
            history: [...session.history, body.item].slice(-60),
            counts: body.counts,
          })
        break
      case 'screens':
        screenCount(body)
        break
      case 'queue':
        showQueue(body)
        break
      case 'playback':
        playback(body)
        break
      case 'mirror':
        stage.mirror(body)
        break
    }
  },
  () => status(false),
)
let configured = false
async function configure() {
  if (configured) return
  const config = await api('settings')
  if (configured) return
  properties.scenes(config.current.scenes.layouts)
  setup(config, go)
  syncLayout(config.current.layout)
  configured = true
}
const manager = pluginDesk(go, async (snapshot, first) => {
  const items = new Map(snapshot.items.map((item) => [item.id, item]))
  const active = (id) => items.get(id).state === 'active'
  screensOnline = active('screens')
  if (!screensOnline) {
    connection.pause()
    status(false)
  } else connection.resume()
  for (const [id, selectors] of Object.entries({
    broadcast: ['#say', '#enqueue'],
    voice: ['#preview'],
    text: ['#generate'],
    avatar: ['#perform', '#appearance button'],
    'avatar-tools': ['#reset'],
    library: ['#upload button'],
    configuration: ['#profile', '#applyMcp', '#applyPolicy'],
  })) {
    for (const button of document.querySelectorAll(selectors.join(','))) {
      if (button.id === 'generate' && !$('cancelGeneration').hidden) continue
      button.disabled = !active(id)
      if (button.disabled)
        button.title = `请在插件管理中启用${items.get(id).title}`
      else if (button.title.startsWith('请在插件管理')) button.title = ''
    }
  }
  $('applyMcp').textContent = active('mcp') ? '保存并连接' : '保存连接配置'
  if (!first) await refresh()
  if (active('configuration')) await configure()
})
async function start() {
  const hash = location.hash.slice(1)
  const initial = pages.includes(hash) ? hash : 'studio'
  await Promise.all([manager.refresh(), refresh()])
  if ($('pluginAlert').dataset.show === 'yes') go('plugins')
  else if (initial !== 'studio' && location.hash.slice(1) === hash) go(initial)
}
start().catch((error) => notice(error.message, true))
setInterval(() => {
  if (document.hidden) return
  refresh().catch(() => {})
  manager.refresh().catch(() => {})
}, 2000)
