import { $, el } from '/shared/net.js'
let timer
export function notice(value, error = false) {
  clearTimeout(timer)
  $('toast').classList.toggle('error', error)
  $('toast').textContent = value
  $('toast').hidden = false
  timer = setTimeout(() => ($('toast').hidden = true), error ? 5200 : 2600)
}
export async function api(path, body, method = body == null ? 'GET' : 'POST') {
  const raw = body instanceof FormData
  const res = await fetch('/api/' + path, {
    method,
    headers: raw || body == null ? {} : { 'Content-Type': 'application/json' },
    body: raw ? body : body == null ? undefined : JSON.stringify(body),
  })
  if (!res.ok) {
    const detail = await res.json().catch(() => ({}))
    const error = Error(detail.error || '操作失败')
    if (res.status === 409) error.current = detail.current
    if (detail.application) error.application = detail.application
    throw error
  }
  if (res.headers.get('Content-Type')?.startsWith('audio/')) return res.blob()
  return res.json()
}
export function action(fn) {
  return async (e) => {
    e?.preventDefault()
    const b = e?.submitter || e?.currentTarget
    if (b?.dataset.busy) return
    if (b) b.dataset.busy = 'true'
    try {
      await fn(e)
    } catch (error) {
      notice(error.message, true)
    } finally {
      if (b) delete b.dataset.busy
    }
  }
}
export function replaceIfCurrent(key, expected, value) {
  return api('settings/' + key, { expected, value }, 'PATCH')
}
export function put(key, data) {
  return api('settings/' + key, data, 'PUT')
}
export function fill(node, map) {
  node.replaceChildren(
    ...Object.entries(map).map(([id, name]) => new Option(name, id)),
  )
}
export function icons() {
  const icons = {
    plug: 'M8 3v5m8-5v5M5 8h14v3a7 7 0 0 1-14 0zM12 18v3',
    diagram:
      'M3 10h5v5H3zM16 3h5v5h-5zM16 16h5v5h-5zM8 12.5h4V5.5h4M12 12.5v6h4',
    refresh: 'M20 10a8 8 0 1 0-1.7 7M20 4v6h-6',
    find: 'M17 10a7 7 0 1 1-14 0 7 7 0 1 1 14 0M15 15l6 6',
    copy: 'M10 9h9q2 0 2 2v8q0 2-2 2h-9q-2 0-2-2v-8q0-2 2-2zM4 15H3V5q0-2 2-2h10v2',
    image:
      'M5 3h14q2 0 2 2v14q0 2-2 2H5q-2 0-2-2V5q0-2 2-2zM3 17l6-6 6 6 3-3 3 3M14 8a1.5 1.5 0 1 0 3 0 1.5 1.5 0 1 0-3 0',
    info: 'M12 22a10 10 0 1 0 0-20 10 10 0 1 0 0 20M12 11v5m0-9v.1',
    user: 'M12 12a4 4 0 1 0 0-8 4 4 0 1 0 0 8M4 21a8 6 0 0 1 16 0',
    stop: 'M7 5h10q2 0 2 2v10q0 2-2 2H7q-2 0-2-2V7q0-2 2-2z',
    layers: 'M2 7l10-5 10 5-10 5zM2 12l10 5 10-5M2 17l10 5 10-5',
    chat: 'M7 18H6a4 4 0 0 1-4-4V8a4 4 0 0 1 4-4h12a4 4 0 0 1 4 4v6a4 4 0 0 1-4 4h-6l-5 4zM7 11h.2m4.7 0h.2m4.7 0h.2',
    trash: 'M3 6h18M9 6V3h6v3M5 6l1 15h12l1-15m-9 5v5m4-5v5',
    send: 'M3 10L22 2l-7 20-4-8zM11 14 22 2',
    phones:
      'M3 15v-3a9 9 0 0 1 18 0v3M3 15a3 3 0 0 1 3-3h1v8H6a3 3 0 0 1-3-3zM21 15a3 3 0 0 0-3-3h-1v8h1a3 3 0 0 0 3-3z',
    star: 'M12 2q2 8 10 10-8 2-10 10-2-8-10-10 8-2 10-10z',
    music: 'M9 17V6l11-3v12M9 17c0 4-7 5-7 1s7-5 7-1M20 15c0 4-7 5-7 1s7-5 7-1',
    screen: 'M3 4h18v13H3zM12 17v3m-5 0h10',
    mic: 'M9 6a3 3 0 1 1 6 0v6a3 3 0 1 1-6 0zM5 11a7 7 0 1 0 14 0M12 18v3m-4 0h8',
    box: 'M3 7l9-5 9 5v10l-9 5-9-5zM3 7l9 5 9-5m-9 5v10M7 5l9 5',
    sliders:
      'M3 7h4m5 0h9M3 17h9m5 0h4M7 7a2.5 2.5 0 1 0 5 0a2.5 2.5 0 1 0-5 0M12 17a2.5 2.5 0 1 0 5 0a2.5 2.5 0 1 0-5 0',
    window: 'M3 4h18v16H3zM3 9h18M7 6.5h.1',
    face: 'M3 12a9 9 0 1 0 18 0a9 9 0 1 0-18 0M9 9v1m6-1v1M8 14q4 5 8 0',
    link: 'M6 18 18 6M7 6h11v11',
  }
  for (const i of document.querySelectorAll('[data-icon]'))
    i.innerHTML = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-linecap="round" stroke-linejoin="round" stroke-width="1.8"><path d="${icons[i.dataset.icon]}"/></svg>`
}
export function choice(container, options) {
  let choice = Object.keys(options)[0]
  for (const [id, name] of Object.entries(options)) {
    const b = el('button', '', name)
    b.dataset.choice = id
    b.setAttribute('aria-pressed', id === choice)
    b.onclick = () => {
      choice = id
      for (const node of container.children)
        node.setAttribute('aria-pressed', node === b)
    }
    container.append(b)
  }
  return () => choice
}
