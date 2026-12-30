import { $ } from '/shared/net.js'

const video = $('capturePreview'),
  canvas = document.createElement('canvas'),
  ctx = canvas.getContext('2d', { alpha: false }),
  start = $('captureStart'),
  stop = $('captureStop'),
  status = $('captureStatus')
let feed,
  socket,
  timer,
  generation = 0

function finish(message) {
  generation++
  clearTimeout(timer)
  const previous = socket
  socket = null
  previous?.close()
  feed?.getTracks().forEach((track) => track.stop())
  feed = null
  video.srcObject = null
  start.disabled = false
  stop.disabled = true
  status.textContent = message
}

function open(version) {
  const connection = (socket = new WebSocket(
    `ws://${location.host}/capture/desktop`,
  ))
  connection.onclose = ({ code }) => {
    if (socket !== connection || version !== generation) return
    clearTimeout(timer)
    if (code === 1008) return finish('画面源已被占用，或采集已停止。')
    status.textContent = '画面连接中断，正在重连…'
    timer = setTimeout(() => open(version), 1300)
  }
  connection.onopen = () => {
    status.textContent = '正在发送游戏画面'
    frame(version, connection)
  }
}

function frame(version, connection) {
  if (
    version !== generation ||
    connection !== socket ||
    connection.readyState !== 1
  )
    return
  const next = () => {
    if (
      version === generation &&
      connection === socket &&
      connection.readyState === 1
    )
      timer = setTimeout(() => frame(version, connection), 55)
  }
  if (
    video.readyState < 2 ||
    !video.videoWidth ||
    connection.bufferedAmount > 256 * 1024
  )
    return next()
  const factor = Math.min(1, 1280 / video.videoWidth, 720 / video.videoHeight)
  const width = Math.max(1, Math.round(video.videoWidth * factor)),
    height = Math.max(1, Math.round(video.videoHeight * factor))
  if (canvas.width !== width) canvas.width = width
  if (canvas.height !== height) canvas.height = height
  ctx.drawImage(video, 0, 0, width, height)
  canvas.toBlob(
    (image) => {
      if (
        version !== generation ||
        connection !== socket ||
        connection.readyState !== 1
      )
        return
      if (image && image.size <= 512 * 1024) connection.send(image)
      next()
    },
    'image/jpeg',
    0.72,
  )
}

start.onclick = async () => {
  start.disabled = true
  const version = ++generation
  try {
    if (!navigator.mediaDevices?.getDisplayMedia)
      throw Error('当前浏览器不支持窗口采集')
    const selected = await navigator.mediaDevices.getDisplayMedia({
      video: { frameRate: { ideal: 20, max: 30 } },
      audio: false,
    })
    if (version !== generation) {
      selected.getTracks().forEach((track) => track.stop())
      return
    }
    feed = selected
    feed.getVideoTracks()[0].addEventListener(
      'ended',
      () => {
        if (version === generation) finish('窗口共享已结束')
      },
      { once: true },
    )
    video.srcObject = feed
    await video.play()
    if (version !== generation) return
    stop.disabled = false
    open(version)
  } catch (error) {
    if (version === generation)
      finish(
        error.name === 'NotAllowedError' ? '未选择共享窗口' : error.message,
      )
  }
}
stop.onclick = () => finish('已停止采集')
window.addEventListener('pagehide', () => finish('已停止采集'))
