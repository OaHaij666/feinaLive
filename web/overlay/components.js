import { instanceKey } from '/shared/widgets.js'
import { music } from './music.js'
import { dice, countdown } from './extras.js'
const factories = { music, timer: countdown, dice }
export function components(send, paint) {
  const handlers = new Map(),
    active = new Map()
  let owner = false,
    tracks = [],
    roomId,
    duck = false
  function show(kind, value) {
    paint({ kind, value })
    if (owner) send('mirror', { kind, value })
  }
  function register() {
    handlers.clear()
    if (!owner) return
    const list = []
    function add(name, description, run, properties = {}) {
      handlers.set(name, run)
      list.push({
        name,
        description,
        parameters: {
          type: 'object',
          properties,
          required: Object.keys(properties),
          additionalProperties: false,
        },
      })
    }
    for (const [key, plugin] of active)
      plugin.register((name, ...args) =>
        add(key + name.slice(name.indexOf('.')), ...args),
      )
    send('tools', list)
  }
  function release() {
    for (const plugin of active.values()) plugin.stop?.()
    active.clear()
    handlers.clear()
  }
  return {
    reset() {
      owner = false
      release()
    },
    sync(layout, primary = owner) {
      const acquired = primary && !owner
      owner = primary
      if (!owner) return
      const kinds = new Map(layout.items.map((w) => [instanceKey(w), w.kind]))
      for (const [kind, plugin] of active)
        if (!kinds.has(kind)) {
          plugin.stop?.()
          active.delete(kind)
        }
      for (const [key, kind] of kinds)
        if (!active.has(key) && Object.hasOwn(factories, kind)) {
          if (kind === 'music' && key !== kind) continue
          const plugin = factories[kind]((_, value) => show(key, value))
          active.set(key, plugin)
          plugin.tracks?.(tracks)
          plugin.focus?.(duck)
        }
      if (acquired) for (const plugin of active.values()) plugin.reset?.()
      register()
    },
    tracks(list) {
      tracks = list
      for (const plugin of active.values()) plugin.tracks?.(tracks)
    },
    focus(on) {
      duck = on
      for (const plugin of active.values()) plugin.focus?.(on)
    },
    room(session) {
      if (roomId === session?.id) return
      roomId = session?.id
      for (const plugin of active.values()) plugin.reset?.()
    },
    event(e) {
      for (const plugin of active.values()) plugin.event?.(e)
    },
    async invoke({ id, name, args }) {
      try {
        if (!handlers.has(name)) throw Error('组件已移除')
        send('result', { id, result: await handlers.get(name)(args) })
      } catch (e) {
        send('result', { id, error: e.message })
      }
    },
  }
}
