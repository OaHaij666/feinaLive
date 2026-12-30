import { mountOutput } from '/shared/avatar/output.js'

const stream = mountOutput(document.getElementById('portrait'))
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
