import { $, connect } from '/shared/net.js'
import { canvas } from '/shared/canvas.js'
import { resolveLayout } from '/shared/widgets.js'
import { player } from './player.js'
import { components } from './components.js'
const stage = canvas($('stage'))
let session,
  owner = false
const post = (...args) => send(...args),
  audio = player(post),
  plugins = components(post, stage.mirror)
function playback(body) {
  audio.command('playback', body)
  $('caption').textContent = body.phase === 'playing' ? body.text : ''
  plugins.focus(body.phase === 'playing')
}
function load(value) {
  session = value
  stage.update(value)
  plugins.room(value.room)
}
function reset() {
  owner = false
  audio.clear()
  plugins.reset()
  $('caption').textContent = ''
  stage.update({ history: [], counts: {} })
}
const send = connect(({ type, body }) => {
  switch (type) {
    case 'init':
      owner = body.owner
      body.layout = resolveLayout(body.layout)
      stage.render(body.layout)
      plugins.tracks(body.tracks)
      plugins.sync(body.layout, owner)
      load(body.session)
      for (const [kind, value] of Object.entries(body.values))
        stage.mirror({ kind, value })
      playback(body.playback)
      break
    case 'layout':
      stage.render(resolveLayout(body))
      plugins.sync(stage.snapshot())
      break
    case 'session':
      load(body)
      break
    case 'event':
      if (session?.room?.id === body.item.session) {
        session.history = [...session.history, body.item].slice(-60)
        session.counts = body.counts
        stage.update(session)
        plugins.event(body.item)
      }
      break
    case 'playback':
      playback(body)
      break
    case 'tracks':
      plugins.tracks(body)
      break
    case 'invoke':
      if (owner) plugins.invoke(body)
      break
    case 'mirror':
      if (!owner) stage.mirror(body)
      break
    default:
      if (owner) audio.command(type, body)
  }
}, reset)
