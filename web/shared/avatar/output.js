import { connect } from '../net.js'

export function mountOutput(container, load = (name) => import(`./${name}`)) {
  let active
  function reset() {
    active?.driver?.close?.()
    active = null
    container.replaceChildren()
  }
  async function draw(output) {
    if (!output.driver || output.drawing) return
    output.drawing = true
    try {
      while (active === output && output.pending) {
        const next = output.pending
        output.pending = null
        await output.driver.frame(next)
      }
    } catch {
      if (active === output) reset()
    } finally {
      output.drawing = false
    }
  }
  function configure(name) {
    reset()
    if (!name || !/^[a-z][a-z0-9_-]{0,63}\.js$/.test(name)) return
    const output = (active = {})
    load(name)
      .then(({ mount }) => {
        if (active !== output) return
        const view = document.createElement('canvas')
        view.width = view.height = 512
        view.setAttribute('aria-label', '飞娜透明画面')
        container.append(view)
        output.driver = mount(view)
        return draw(output)
      })
      .catch(() => {
        if (active === output) reset()
      })
  }
  const stream = connect((packet) => {
    if (packet.type === 'mount') configure(packet.module)
    else if (active) {
      active.pending = packet
      draw(active)
    }
  }, reset)
  return {
    pause() {
      stream.pause()
      reset()
    },
    resume: stream.resume,
  }
}
