export function music(show) {
  const queue = []
  let song,
    tracks = [],
    duck = false
  function stop() {
    if (song) {
      song.onended = song.onerror = null
      song.pause()
      song = null
    }
    queue.length = 0
  }
  function next() {
    if (song) {
      song.pause()
      song.onended = song.onerror = null
      song = null
    }
    const track = queue.shift()
    if (!track) {
      show('music', '等待点歌')
      return
    }
    const audio = (song = new Audio('/tracks/' + track.id))
    audio.volume = duck ? 0.12 : 0.55
    audio.onended = next
    audio.onerror = next
    show('music', track.name)
    audio.play().catch(() => {
      if (song === audio) {
        audio.onerror = null
        song = null
        show('music', '无法播放，请检查声音权限')
      }
    })
  }
  function request({ title }) {
    const track = tracks.find((t) => t.name === title.trim())
    if (!track) throw Error('曲库中没有这首歌')
    if (queue.length >= 30) throw Error('队列已满')
    queue.push(track)
    if (!song) next()
    return { title: track.name, pending: queue.length }
  }
  return {
    stop,
    reset() {
      stop()
      show('music', '等待点歌')
    },
    register(add) {
      add('music.request', '点播曲库中的曲目', request, {
        title: { type: 'string', minLength: 1, maxLength: 90 },
      })
      add('music.next', '切换到下一首', () => {
        next()
        return { skipped: true }
      })
      add('music.queue', '查看等待中的曲目', () => queue.map((t) => t.name))
    },
    tracks(list) {
      tracks = list
      for (let i = queue.length - 1; i >= 0; i--)
        if (!list.some((t) => t.id === queue[i].id)) queue.splice(i, 1)
    },
    event(e) {
      if (e.kind === 'chat' && e.text.startsWith('点歌 ')) {
        try {
          request({ title: e.text.slice(3) })
        } catch {}
      }
    },
    focus(on) {
      duck = on
      if (song) song.volume = on ? 0.12 : 0.55
    },
  }
}
