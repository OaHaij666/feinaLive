import { sourceFor } from './stream.js'
import { $ } from '/shared/net.js'
export function player(send) {
  let context,
    current,
    volume = 0.85
  const unlock = $('unlock')
  function clear() {
    const old = current
    current = null
    unlock.hidden = true
    if (!old) return
    clearInterval(old.poll)
    old.dispose()
    old.element.pause()
    old.element.removeAttribute('src')
    old.element.load()
    old.source.disconnect()
    old.analyser.disconnect()
  }
  function report(c, phase, level = 0) {
    if (c !== current) return
    const position = c.element.currentTime
    const duration = Number.isFinite(c.element.duration)
      ? c.element.duration
      : 0
    send('progress', {
      id: c.id,
      sequence: ++c.seq,
      position,
      phase,
      level,
      duration,
    })
    if (['ended', 'failed'].includes(phase)) clear()
  }
  async function resume(c) {
    if (c !== current) return
    try {
      await Promise.all([context.resume(), c.element.play()])
      if (current === c) unlock.hidden = true
    } catch (e) {
      if (current !== c) return
      if (e.name === 'NotAllowedError') unlock.hidden = false
      else if (e.name !== 'AbortError') report(c, 'failed')
    }
  }
  unlock.onclick = () => {
    if (current) resume(current)
  }
  function start(state) {
    clear()
    context ??= new AudioContext()
    const element = new Audio()
    element.volume = volume
    const analyser = context.createAnalyser()
    analyser.fftSize = 1024
    const source = context.createMediaElementSource(element)
    source.connect(analyser)
    analyser.connect(context.destination)
    const c = (current = {
      element,
      source,
      analyser,
      id: state.id,
      seq: 0,
      poll: null,
    })
    const samples = new Float32Array(analyser.fftSize)
    const pause = (phase) => {
      clearInterval(c.poll)
      report(c, phase)
    }
    element.onpause = () => {
      if (!element.ended) pause('paused')
    }
    element.onwaiting = () => pause('loading')
    element.onended = () => report(c, 'ended')
    element.onerror = () => report(c, 'failed')
    element.onplaying = () => {
      if (current !== c) return
      clearInterval(c.poll)
      c.poll = setInterval(() => {
        if (context.state !== 'running' || element.paused) return
        analyser.getFloatTimeDomainData(samples)
        let sum = 0
        for (const v of samples) sum += v * v
        const rms = Math.sqrt(sum / samples.length)
        report(c, 'playing', Math.max(0, Math.min(1, (rms - 0.008) * 6)))
      }, 40)
    }
    c.dispose = sourceFor(element, state, () => report(c, 'failed'))
    if (context.state !== 'running') unlock.hidden = false
    resume(c)
  }
  return {
    clear,
    command(type, state) {
      if (type === 'play') start(state)
      else if (type === 'playback') {
        volume = state.volume
        if (current) current.element.volume = volume
      } else if (current?.id === state.id) {
        if (type === 'stop') clear()
        if (type === 'pause') current.element.pause()
        if (type === 'resume') resume(current)
      }
    },
  }
}
