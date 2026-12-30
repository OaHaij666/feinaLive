import { el } from './net.js'
import { instanceKey, item, widget, draw, subscribe } from './widgets.js'
export function canvas(root, edit, select) {
  const nodes = new Map()
  let state = { history: [], counts: {} },
    layout,
    portraitURL,
    mirrors = Object.create(null)
  const set = (k, value) => {
    const node = nodes.get(k)?.querySelector('.value')
    if (node && node.textContent !== value) node.textContent = value
  }
  let subscriptions = []
  function update(session) {
    state = session
    for (const entry of subscriptions) entry.update?.(state)
  }
  function mount(w) {
    const node = el('div', 'widget ' + w.kind)
    const key = instanceKey(w)
    node.dataset.instance = key
    nodes.set(key, node)
    draw(node, w.kind)
    const title = node.querySelector('.badge span,.track small')
    if (title && w.label) title.textContent = w.label
    node.style.opacity = w.opacity ?? 1
    root.append(node)
    subscriptions.push(
      subscribe(w.kind, node, (value) => set(key, value), w, portraitURL),
    )
    function position() {
      node.style.left = w.x * 100 + '%'
      node.style.top = w.y * 100 + '%'
      node.style.transform = `translate(${-w.x * 100}%,${-w.y * 100}%) scale(${w.scale})`
      node.style.transformOrigin = `${w.x * 100}% ${w.y * 100}%`
    }
    position()
    if (!edit) return
    const remove = el('button', 'remove', '×'),
      grip = el('button', 'resize', '↘')
    const label = widget(w.kind)?.label || w.kind
    node.tabIndex = 0
    node.onfocus = () => select?.(key)
    node.setAttribute('role', 'group')
    node.setAttribute('aria-label', label + '，方向键移动，按住 Shift 加速')
    remove.title = '移除' + label
    grip.title = '缩放' + label + '，可用左右方向键'
    for (const button of [remove, grip])
      button.setAttribute('aria-label', button.title)
    node.append(remove, grip)
    remove.onclick = () => {
      layout.items = layout.items.filter((i) => i !== w)
      render(layout)
      edit()
    }
    const clamp = (n, b) => Math.max(0, Math.min(1, n / Math.max(1, b)))
    function scale(n) {
      w.scale = Math.max(
        0.5,
        Math.min(
          1.45,
          n,
          1 /
            Math.max(
              node.offsetWidth / root.clientWidth,
              node.offsetHeight / root.clientHeight,
            ),
        ),
      )
      position()
      edit()
    }
    function move(x, y, deltaX, deltaY) {
      const width = root.clientWidth - node.offsetWidth * w.scale
      const height = root.clientHeight - node.offsetHeight * w.scale
      w.x = clamp(x * width + deltaX, width)
      w.y = clamp(y * height + deltaY, height)
      position()
      edit()
    }
    node.onkeydown = (e) => {
      if (e.target !== node) return
      const delta = {
        ArrowLeft: [-1, 0],
        ArrowRight: [1, 0],
        ArrowUp: [0, -1],
        ArrowDown: [0, 1],
      }[e.key]
      if (!delta) return
      e.preventDefault()
      const step = e.shiftKey ? 10 : 1
      move(w.x, w.y, step * delta[0], step * delta[1])
    }
    grip.onkeydown = (e) => {
      if (['ArrowLeft', 'ArrowRight'].includes(e.key)) {
        e.preventDefault()
        scale(w.scale + (e.key === 'ArrowLeft' ? -0.05 : 0.05))
      }
    }
    node.onpointerdown = (e) => {
      if (e.target === remove || e.button !== 0) return
      if (e.target !== grip) node.focus({ preventScroll: true })
      node.setPointerCapture(e.pointerId)
      const { x, y, scale: s } = w
      node.onpointermove = (m) => {
        if (e.target === grip)
          return scale(s + (m.clientX - e.clientX) / node.offsetWidth)
        move(x, y, m.clientX - e.clientX, m.clientY - e.clientY)
      }
      node.onlostpointercapture = () => (node.onpointermove = null)
    }
  }
  function render(value) {
    layout = value
    root.dataset.theme = value.theme
    for (const entry of subscriptions) entry.close?.()
    subscriptions = []
    root.replaceChildren()
    nodes.clear()
    for (const key of Object.keys(mirrors))
      if (!value.items.some((w) => instanceKey(w) === key)) delete mirrors[key]
    for (const w of value.items) mount(w)
    update(state)
    for (const [k, v] of Object.entries(mirrors)) set(k, v)
  }
  return {
    render,
    update,
    portrait(url) {
      portraitURL = url
    },
    mirror({ kind, value }) {
      if (nodes.has(kind) && typeof value === 'string') {
        mirrors[kind] = value
        set(kind, value)
      }
    },
    snapshot: () => layout,
    add(k) {
      if (!nodes.has(k)) {
        layout.items.push(item(k))
        render(layout)
        edit()
      }
    },
    has: (k) => nodes.has(k),
  }
}
