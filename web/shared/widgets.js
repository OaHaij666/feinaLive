import { el } from './net.js'
import { gamePicture } from './game.js'
export const names = {
  frame: '游戏画面',
  avatar: '数字人',
  chat: '弹幕',
  stats: '统计',
  clock: '时钟',
  music: '点歌',
  timer: '倒计时',
  dice: '骰子',
}
const positions = {
  frame: [0.074, 0.326],
  avatar: [0.77, 0.81],
  chat: [0.96, 0.326],
  stats: [0.374, 0.949],
  clock: [0.032, 0.949],
  music: [0.955, 0.949],
  timer: [0.37, 0.14],
  dice: [0.61, 0.65],
}
export function instanceKey(w) {
  return w.instance > 1 ? `${w.kind}_${w.instance}` : w.kind
}
export function item(kind) {
  const [x, y] = positions[kind]
  return {
    instance: 1,
    opacity: 1,
    label: '',
    kind,
    x,
    y,
    scale: 1,
    source: '',
  }
}
export const widgetIcons = {
  avatar: 'M3 12a9 9 0 1 0 18 0a9 9 0 1 0-18 0zM8 10h.1m7.9 0h.1m-7 4q3 4 6 0',
  frame:
    'M9 4H5q-2 0-2 2v3m12-5h4q2 0 2 2v3M3 15v3q0 2 2 2h4m12-5v3q0 2-2 2h-4',
  music: 'M9 17V6l11-3v12M9 17c0 4-7 5-7 1s7-5 7-1M20 15c0 4-7 5-7 1s7-5 7-1',
  chat: 'M5 18q-3 0-3-3V7q0-3 3-3h14q3 0 3 3v8q0 3-3 3h-7l-6 4v-4zM7 10h.1m5 0h.1m5 0h.1',
  stats: 'M4 19v-6m6 6V5m6 14V9m5 10V3',
  clock: 'M12 2a10 10 0 1 0 .001 0M12 7v6l4 2',
  timer: 'M12 5a8 8 0 1 0 .001 0M12 9v5M9 2h6',
  dice: 'M4 4h16v16H4zM8 8h.1M16 16h.1M12 12h.1',
}
const plane = `<svg viewBox="0 0 138 100" fill="none" aria-hidden="true"><path d="M5 82Q38 107 52 82C64 56 21 68 40 80Q53 91 83 55" stroke="#80baff" stroke-width="3" stroke-dasharray="5 6"/><g stroke="#448ff2" stroke-linejoin="round" stroke-width="3"><path fill="#fff" d="M26 34L120 8 88 82 66 57 49 68 51 47Z"/><path fill="#bde7ff" d="M49 68L51 47 120 8 66 57Z"/><path fill="#80bbff" d="M49 68L66 57 61 50Z"/></g><path fill="#ffcc69" d="M22 5l4 10 9 3-9 3-4 9-3-9-10-3 10-3zm94 56 3 8 9 3-9 3-3 9-3-9-8-3 8-3z"/></svg>`
export function row(o) {
  const li = el('div', 'entry event-' + o.kind)
  li.append(
    el('b', '', o.user),
    el('span', '', o.kind === 'gift' ? '送出 ' + o.text : o.text),
  )
  return li
}
export function resolveLayout(layout) {
  return {
    ...layout,
    items:
      layout.items ?? ['frame', 'chat', 'clock', 'music', 'stats'].map(item),
  }
}
export function draw(node, kind) {
  if (!Object.hasOwn(names, kind)) {
    node.textContent = '未安装组件 · ' + kind
    return
  }
  if (kind === 'avatar') return
  if (kind === 'frame') {
    node.innerHTML =
      '<i></i><i></i><i></i><i></i><img class="pin" alt="" src="/shared/pin.svg"><img class="bow" alt="" src="/shared/bow.svg">'
    return
  }
  if (kind === 'stats') {
    const chat = el('span', 'metric')
    const gifts = el('span', 'metric')
    chat.innerHTML = `<svg viewBox="0 0 24 24" aria-hidden="true"><path d="${widgetIcons.chat}"/></svg>弹幕<strong></strong>`
    gifts.innerHTML =
      '<img src="/shared/gift.svg" alt=""/>礼物<strong></strong>'
    node.append(chat, gifts)
    return
  }
  const header = el('div', 'badge')
  header.innerHTML = `<svg viewBox="0 0 24 24"><path d="${widgetIcons[kind]}"/></svg>`
  const value = el('strong', 'value')
  node.append(header, value)
  if (kind === 'chat') {
    header.append(el('span', '', '弹幕放映厅'))
    const empty = el('div', 'empty')
    empty.innerHTML = plane
    empty.append(el('span', '', '等待第一条弹幕'))
    node.append(empty)
  } else if (kind === 'music') {
    const box = el('div', 'track')
    box.append(el('small', '', '点歌电台'), value)
    node.append(box)
    value.textContent = '等待点歌'
  } else if (kind === 'timer') value.textContent = '00:00'
  else if (kind === 'dice') value.textContent = '⚄'
}

export function subscribe(kind, node, set, widget, portraitURL) {
  if (kind === 'frame' && widget.source) return gamePicture(node, widget.source)
  if (kind === 'avatar' && portraitURL) {
    const frame = el('iframe', 'avatarPicture')
    frame.title = '数字人画面'
    frame.src = portraitURL
    node.prepend(frame)
    return { close: () => frame.remove() }
  }
  if (kind === 'clock') {
    const tick = () =>
      set(new Date().toLocaleTimeString('zh-CN', { hour12: false }))
    tick()
    const t = setInterval(tick, 1000)
    return { close: () => clearInterval(t) }
  }
  if (kind === 'chat')
    return {
      update({ history }) {
        node
          .querySelector('.value')
          .replaceChildren(...history.slice(-8).map(row))
        node.querySelector('.empty').hidden = !!history.length
      },
    }
  if (kind === 'stats') {
    const [chat, gifts] = node.querySelectorAll('.metric strong')
    const format = new Intl.NumberFormat('zh-CN', {
      notation: 'compact',
      maximumFractionDigits: 1,
    })
    return {
      update({ counts }) {
        chat.textContent = format.format(counts.chat || 0)
        gifts.textContent = format.format(counts.gift || 0)
      },
    }
  }
  return {}
}
