export function mount(view) {
  const ctx = view.getContext('2d')
  let closed = false
  return {
    async frame(packet) {
      const scale =
        new Uint8Array(await packet.slice(0, 1).arrayBuffer())[0] / 100
      const image = await createImageBitmap(
        packet.slice(1, packet.size, 'image/png'),
      )
      try {
        if (closed) return
        view.style.transform = `scale(${scale})`
        ctx.clearRect(0, 0, view.width, view.height)
        ctx.drawImage(image, 0, 0)
        view.dataset.driver = 'tha'
      } finally {
        image.close()
      }
    },
    close() {
      closed = true
    },
  }
}
