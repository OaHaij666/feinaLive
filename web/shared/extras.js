export function dice(show) {
  return {
    reset() {
      show('dice', '⚄')
    },
    register(add) {
      add('dice.roll', '掷一枚六面骰子', () => {
        const value = Math.floor(Math.random() * 6) + 1
        show('dice', String.fromCodePoint(0x267f + value))
        return { value }
      })
    },
  }
}
export function countdown(show) {
  let timer
  return {
    reset() {
      clearInterval(timer)
      show('timer', '00:00')
    },
    stop() {
      clearInterval(timer)
    },
    register(add) {
      add(
        'timer.start',
        '启动倒计时',
        ({ seconds }) => {
          clearInterval(timer)
          const end = Date.now() + seconds * 1000
          let last
          function tick() {
            const sec = Math.max(0, Math.ceil((end - Date.now()) / 1000))
            if (last === sec) return
            last = sec
            show(
              'timer',
              [Math.floor(sec / 60), sec % 60]
                .map((v) => String(v).padStart(2, '0'))
                .join(':'),
            )
            if (!sec) clearInterval(timer)
          }
          timer = setInterval(tick, 200)
          tick()
          return { seconds }
        },
        { seconds: { type: 'integer', minimum: 1, maximum: 3600 } },
      )
    },
  }
}
