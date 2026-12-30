import { el } from './net.js'
import { gamePicture } from './game.js'
import { music } from './music.js'
import { dice, countdown } from './extras.js'

const definitions = new Map()

export function registerWidget(kind, definition) {
  if (!/^[a-z][a-z0-9_-]{0,31}$/.test(kind) || definitions.has(kind))
    throw Error('组件类型无效或已注册')
  definitions.set(kind, Object.freeze(definition))
}

export function widget(kind) {
  return definitions.get(kind)
}

export function widgetEntries() {
  return definitions.entries()
}

export function instanceKey(w) {
  return w.instance > 1 ? `${w.kind}_${w.instance}` : w.kind
}

export function item(kind) {
  const [x, y] = widget(kind).position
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

export function resolveLayout(layout) {
  const defaults = [...widgetEntries()]
    .filter(([, definition]) => definition.defaultOrder != null)
    .sort(([, a], [, b]) => a.defaultOrder - b.defaultOrder)
  return {
    ...layout,
    items: layout.items ?? defaults.map(([kind]) => item(kind)),
  }
}

function badge(node, icon, text = '') {
  const header = el('div', 'badge')
  header.innerHTML = `<svg viewBox="0 0 24 24"><path d="${icon}"/></svg>`
  const value = el('strong', 'value', text)
  node.append(header, value)
  return { header, value }
}

export function draw(node, kind) {
  const definition = widget(kind)
  if (!definition) {
    node.textContent = '未安装组件 · ' + kind
    return
  }
  if (definition.draw) definition.draw(node, definition.icon)
  else badge(node, definition.icon ?? '', definition.initial)
}

export function subscribe(kind, node, set, config, portraitURL) {
  return widget(kind)?.mount?.({ node, set, config, portraitURL }) ?? {}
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

registerWidget('frame', {
  label: '游戏画面',
  position: [0.074, 0.326],
  defaultOrder: 0,
  icon: 'M9 4H5q-2 0-2 2v3m12-5h4q2 0 2 2v3M3 15v3q0 2 2 2h4m12-5v3q0 2-2 2h-4',
  draw(node) {
    node.innerHTML =
      '<i></i><i></i><i></i><i></i><img class="pin" alt="" src="/shared/pin.svg"><img class="bow" alt="" src="/shared/bow.svg">'
  },
  mount: ({ node, config }) =>
    config.source ? gamePicture(node, config.source) : null,
})
registerWidget('avatar', {
  label: '数字人',
  position: [0.77, 0.81],
  icon: 'M3 12a9 9 0 1 0 18 0a9 9 0 1 0-18 0zM8 10h.1m7.9 0h.1m-7 4q3 4 6 0',
  draw() {},
  mount({ node, portraitURL }) {
    if (!portraitURL) return
    const frame = el('iframe', 'avatarPicture')
    frame.title = '数字人画面'
    frame.src = portraitURL
    node.prepend(frame)
    return { close: () => frame.remove() }
  },
})
registerWidget('chat', {
  label: '弹幕',
  position: [0.96, 0.326],
  defaultOrder: 1,
  icon: 'M5 18q-3 0-3-3V7q0-3 3-3h14q3 0 3 3v8q0 3-3 3h-7l-6 4v-4zM7 10h.1m5 0h.1m5 0h.1',
  draw(node, icon) {
    badge(node, icon).header.append(el('span', '', '弹幕放映厅'))
    const empty = el('div', 'empty')
    empty.innerHTML = plane
    empty.append(el('span', '', '等待第一条弹幕'))
    node.append(empty)
  },
  mount({ node }) {
    return {
      update({ history }) {
        node
          .querySelector('.value')
          .replaceChildren(...history.slice(-8).map(row))
        node.querySelector('.empty').hidden = !!history.length
      },
    }
  },
})
registerWidget('stats', {
  label: '统计',
  position: [0.374, 0.949],
  defaultOrder: 4,
  icon: 'M4 19v-6m6 6V5m6 14V9m5 10V3',
  draw(node) {
    const chat = el('span', 'metric')
    const gifts = el('span', 'metric')
    chat.innerHTML = `<svg viewBox="0 0 24 24" aria-hidden="true"><path d="${widget('chat').icon}"/></svg>弹幕<strong></strong>`
    gifts.innerHTML =
      '<img src="/shared/gift.svg" alt=""/>礼物<strong></strong>'
    node.append(chat, gifts)
  },
  mount({ node }) {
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
  },
})
registerWidget('clock', {
  label: '时钟',
  position: [0.032, 0.949],
  defaultOrder: 2,
  icon: 'M12 2a10 10 0 1 0 .001 0M12 7v6l4 2',
  mount({ set }) {
    const tick = () =>
      set(new Date().toLocaleTimeString('zh-CN', { hour12: false }))
    tick()
    const t = setInterval(tick, 1000)
    return { close: () => clearInterval(t) }
  },
})
registerWidget('music', {
  label: '点歌',
  position: [0.955, 0.949],
  defaultOrder: 3,
  icon: 'M9 17V6l11-3v12M9 17c0 4-7 5-7 1s7-5 7-1M20 15c0 4-7 5-7 1s7-5 7-1',
  create: music,
  singleton: true,
  draw(node, icon) {
    const { value } = badge(node, icon, '等待点歌')
    const box = el('div', 'track')
    box.append(el('small', '', '点歌电台'), value)
    node.append(box)
  },
})
registerWidget('timer', {
  label: '倒计时',
  position: [0.37, 0.14],
  initial: '00:00',
  icon: 'M12 5a8 8 0 1 0 .001 0M12 9v5M9 2h6',
  create: countdown,
})
registerWidget('dice', {
  label: '骰子',
  position: [0.61, 0.65],
  initial: '⚄',
  icon: 'M4 4h16v16H4zM8 8h.1M16 16h.1M12 12h.1',
  create: dice,
})
