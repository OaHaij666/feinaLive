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
let captionTimer,
  playing = false,
  captionVersion = 0
function clearCaption() {
  captionVersion++
  clearTimeout(captionTimer)
  $('caption').textContent = ''
}
function line(text, id, epoch) {
  if (playing) return
  clearCaption()
  const version = captionVersion
  const chars = Array.from(text)
  function next() {
    const part = chars.splice(0, 35).join('')
    $('caption').textContent = part
    if (part) {
      if (!chars.length && id && owner) {
        requestAnimationFrame(() =>
          requestAnimationFrame(() => {
            if (owner && !playing && version === captionVersion)
              post('caption', { id, epoch })
          }),
        )
      }
      captionTimer = setTimeout(next, Math.max(3600, part.length * 145))
    }
  }
  next()
}
function playback(body) {
  audio.command('playback', body)
  if (body.volume_only) return
  playing = body.phase === 'playing'
  clearCaption()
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
  playing = false
  clearCaption()
  audio.clear()
  plugins.reset()
  stage.update({ history: [], counts: {} })
}
const send = connect(({ type, body }) => {
  switch (type) {
    case 'init':
      owner = body.owner
      stage.portrait(`http://${location.hostname}:${body.portrait_port}/`)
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
    case 'line':
      line(body.text, body.id, body.epoch)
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
