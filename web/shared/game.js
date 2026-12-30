import { connect, el } from './net.js'

export function gamePicture(node, source) {
  const image = el('img', 'gamePicture'),
    status = el('span', 'gameStatus', '等待游戏画面')
  image.alt = ''
  image.hidden = true
  node.append(image, status)
  let url,
    pending,
    drawing = false,
    closed = false,
    generation = 0
  function reset(message) {
    generation++
    pending = null
    image.hidden = true
    image.removeAttribute('src')
    if (url) URL.revokeObjectURL(url)
    url = null
    status.hidden = false
    status.textContent = message
  }
  async function draw() {
    if (drawing) return
    drawing = true
    try {
      while (!closed && pending) {
        const next = pending,
          version = generation
        pending = null
        const uri = URL.createObjectURL(next)
        const frame = new Image()
        frame.src = uri
        try {
          await frame.decode()
          if (closed || version !== generation) continue
          image.src = uri
          if (url) URL.revokeObjectURL(url)
          url = uri
          image.hidden = false
          status.hidden = true
        } catch {
          // The next frame can replace a damaged one.
        } finally {
          if (url !== uri) URL.revokeObjectURL(uri)
        }
      }
    } finally {
      drawing = false
    }
  }
  const stream = connect(
    (packet) => {
      if (packet instanceof Blob) {
        pending = packet
        draw()
      } else
        reset(packet.status === 'waiting' ? '等待游戏画面' : '游戏画面已断开')
    },
    () => reset('游戏画面已断开'),
    `/game/${encodeURIComponent(source)}`,
  )
  return {
    close() {
      closed = true
      stream.close()
      reset('')
    },
  }
}
