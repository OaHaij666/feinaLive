import { connect } from '/shared/net.js'
const view = document.querySelector('canvas'),
  ctx = view.getContext('2d'),
  image = new Image()
image.src = '/feina.png'
let seq = 0
const stream = connect(
  async (packet) => {
    const stamp = ++seq
    if (packet instanceof Blob) {
      const scale =
        new Uint8Array(await packet.slice(0, 1).arrayBuffer())[0] / 100
      const frame = await createImageBitmap(
        packet.slice(1, packet.size, 'image/png'),
      )
      if (stamp === seq) {
        view.style.transform = `scale(${scale})`
        ctx.clearRect(0, 0, 512, 512)
        ctx.drawImage(frame, 0, 0)
        view.dataset.driver = 'tha'
      }
      frame.close()
      return
    }
    await image.decode()
    if (stamp !== seq) return
    const { pose: p, scale } = packet
    const phase = 2 * Math.PI * p.progress
    const tilt =
      p.gesture === 'tilt' || p.mood === 'confused' ? 0.09 * p.weight : 0
    ctx.clearRect(0, 0, 512, 512)
    ctx.save()
    ctx.translate(
      256 + (p.gesture === 'shake' ? 10 * Math.sin(phase * 2) : 0),
      256 + (p.gesture === 'nod' ? 7 * Math.sin(phase) : 0),
    )
    ctx.rotate(tilt)
    ctx.translate(-256, -256)
    ctx.drawImage(image, 64, 0, 384, 512)
    if (p.mouth > 0.03) {
      ctx.beginPath()
      ctx.ellipse(246, 161, 6, 2 + 5 * p.mouth, 0, 0, Math.PI * 2)
      ctx.fillStyle = '#a24d62'
      ctx.fill()
    }
    if (p.mood === 'shy') {
      ctx.fillStyle = '#ff6e8777'
      for (const x of [226, 266]) {
        ctx.beginPath()
        ctx.ellipse(x, 152, 9, 4, 0, 0, Math.PI * 2)
        ctx.fill()
      }
    }
    ctx.restore()
    view.style.transform = `scale(${scale})`
    view.dataset.driver = 'puppet'
  },
  () => {
    seq++
    ctx.clearRect(0, 0, 512, 512)
  },
)
if (window.parent !== window) {
  window.addEventListener('message', (e) => {
    if (
      e.source !== window.parent ||
      e.origin !== `http://${location.hostname}:${Number(location.port) - 2}`
    )
      return
    if (e.data === 'pause-preview') stream.pause()
    if (e.data === 'resume-preview') stream.resume()
  })
}
