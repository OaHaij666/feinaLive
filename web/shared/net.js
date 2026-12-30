export const $ = (id) => document.getElementById(id)
export function connect(receive, offline, path = '/stream') {
  let ws,
    retry,
    closed = false
  function open() {
    ws = new WebSocket(`ws://${location.host}${path}`)
    ws.onmessage = (e) =>
      receive(e.data instanceof Blob ? e.data : JSON.parse(e.data))
    ws.onclose = () => {
      offline?.()
      if (!closed) retry = setTimeout(open, 1300)
    }
  }
  const hide = () => {
    closed = true
    clearTimeout(retry)
    ws?.close()
  }
  const show = (e) => {
    if (e.persisted) location.reload()
  }
  window.addEventListener('pagehide', hide)
  window.addEventListener('pageshow', show)
  open()
  const send = (type, body) => {
    if (ws.readyState === 1) ws.send(JSON.stringify({ type, body }))
  }
  send.pause = () => {
    closed = true
    clearTimeout(retry)
    ws.close(1000)
  }
  send.close = () => {
    window.removeEventListener('pagehide', hide)
    window.removeEventListener('pageshow', show)
    hide()
  }
  send.resume = () => {
    if (!closed) return
    closed = false
    if (ws.readyState === 3) open()
  }
  return send
}
export function el(tag, cls, text) {
  const node = document.createElement(tag)
  node.className = cls
  if (text != null) node.textContent = text
  return node
}
