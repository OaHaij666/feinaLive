// Feed complete and partial MP3 frames into a single continuous browser clock.
export function sourceFor(element, state, fail) {
  const url = '/audio/' + state.id
  if (
    !state.streaming ||
    state.mime !== 'audio/mpeg' ||
    !window.MediaSource?.isTypeSupported(state.mime)
  ) {
    element.src = url
    return () => {}
  }
  const abort = new AbortController()
  const { signal } = abort
  const source = new MediaSource()
  const blob = URL.createObjectURL(source)
  source.addEventListener(
    'sourceopen',
    async () => {
      try {
        const buffer = source.addSourceBuffer(state.mime)
        source.duration = Infinity
        const res = await fetch(url, { signal })
        if (!res.ok) throw Error('播报已过期')
        const reader = res.body.getReader()
        while (!signal.aborted) {
          const { value, done } = await reader.read()
          if (done) {
            source.endOfStream()
            return
          }
          await new Promise((resolve, reject) => {
            const detach = () => {
              buffer.removeEventListener('updateend', finish)
              buffer.removeEventListener('error', error)
              signal.removeEventListener('abort', error)
            }
            const finish = () => {
              detach()
              resolve()
            }
            const error = () => {
              detach()
              reject(Error('流式播放已中断'))
            }
            buffer.addEventListener('updateend', finish)
            buffer.addEventListener('error', error)
            signal.addEventListener('abort', error)
            buffer.appendBuffer(value)
          })
        }
      } catch {
        if (!signal.aborted) fail()
      }
    },
    { once: true, signal },
  )
  element.src = blob
  return () => {
    abort.abort()
    URL.revokeObjectURL(blob)
  }
}
