export function mount(view) {
  const ctx = view.getContext('2d'),
    image = new Image()
  image.src = '/feina.png'
  const ready = image.decode()
  let closed = false
  return {
    async frame(packet) {
      await ready
      if (closed) return
      const { pose: p } = packet.data
      const { scale } = packet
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
    close() {
      closed = true
    },
  }
}
