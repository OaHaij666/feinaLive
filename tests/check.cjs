const { chromium } = require('playwright'),
  assert = require('node:assert/strict')
const base = Number(process.env.FEINA_TEST_PORT)
if (!base || base === 9280) throw Error('Use tests/browser.py')
const url = (i) => `http://127.0.0.1:${base + i}/`
;(async () => {
  const browser = await chromium.launch({
    channel: 'msedge',
    args: ['--mute-audio', '--autoplay-policy=no-user-gesture-required'],
  })
  const errors = []
  async function page(i) {
    const p = await browser.newPage({
      viewport: { width: 1440, height: i ? 810 : 940 },
    })
    p.setDefaultTimeout(8500)
    p.on('pageerror', (e) => {
      errors.push(e.message)
      console.log('JS', i, e.message)
    })
    p.on('console', (e) => {
      if (e.type() === 'error') console.log('Console', i, e.text())
    })
    if (i < 2)
      await p.route('**/shared/widgets.js', async (route) => {
        const script = await route.fetch()
        const fixture = `
registerWidget('fixture', {
  label: '注册测试组件', position: [0.35, 0.3], initial: '待调用', icon: 'M4 4h16v16H4z',
  create(show) {
    return { register(add) {
      add('fixture.ping', '验证组件注册', () => {
        show('fixture', '已调用')
        return { ok: true }
      })
    } }
  },
})`
        await route.fulfill({
          response: script,
          body: (await script.text()) + fixture,
        })
      })
    await p.goto(url(i))
    return p
  }
  async function api(key, data, method = data ? 'POST' : 'GET') {
    const res = await fetch(url(0) + 'api/' + key, {
      method,
      headers: { 'Content-Type': 'application/json' },
      body: data ? JSON.stringify(data) : undefined,
    })
    if (!res.ok) throw Error(await res.text())
    return res.json()
  }
  try {
    const a = await page(0),
      l = await page(1),
      r = await page(1),
      v = await page(2)
    await a.locator('#mood option').first().waitFor({ state: 'attached' })
    await a.locator('.clock').waitFor()
    await l.locator('.clock').waitFor()
    await v.locator('canvas[data-driver=tha]').waitFor({ timeout: 25000 })
    const beforeMove = await a.locator('.frame').boundingBox()
    await a.locator('.frame').press('Shift+ArrowRight')
    assert((await a.locator('.frame').boundingBox()).x > beforeMove.x + 9)
    await a.click('#undo')
    assert.equal((await a.locator('.frame').boundingBox()).x, beforeMove.x)
    await a.selectOption('#theme', 'ice')
    assert.equal(await a.locator('#stage').getAttribute('data-theme'), 'ice')
    assert.equal(await l.locator('#stage').getAttribute('data-theme'), 'sky')
    await a.click('#undo')
    assert.equal(await a.inputValue('#theme'), 'sky')
    assert(await a.isDisabled('#save'))
    await a.mouse.move(0, 0)
    await a.screenshot({ path: 'var/studio.png', fullPage: true })
    assert.equal(await a.locator('#scene').getAttribute('aria-pressed'), 'true')
    await a.click('#scene')
    assert.equal(await a.locator('.board.scenic').count(), 0)
    assert(await a.isDisabled('#save'))
    assert.equal(
      await l.evaluate(() =>
        performance
          .getEntriesByType('resource')
          .some(
            ({ name }) =>
              name.includes('dusk.webp') || name.includes('day.webp'),
          ),
      ),
      false,
    )
    assert.equal(
      await a
        .locator('.frame')
        .evaluate((node) =>
          getComputedStyle(node, ':before').content.includes('OBS'),
        ),
      true,
    )
    await a.click('#scene')
    assert(await a.isDisabled('#save'))
    const styles = (page) =>
      page.evaluate(() =>
        Array.from(document.querySelectorAll('.stage .widget'), (node) => {
          const style = getComputedStyle(node)
          return [
            style.backgroundColor,
            style.color,
            style.borderColor,
            style.backgroundImage,
          ]
        }),
      )
    assert.deepEqual(await styles(a), await styles(l))
    await v.screenshot({ path: 'var/portrait.png', omitBackground: true })
    for (const i of [1, 2])
      for (const route of [
        'state',
        'settings',
        'room',
        'plugins',
        'activities',
        'activities/memory',
      ])
        assert.equal((await fetch(url(i) + 'api/' + route)).status, 404)
    console.log('3 surfaces ready')
    await a.click('[data-page=activities]')
    await a.waitForFunction(
      () => !document.querySelector('#saveMemory').disabled,
    )
    await a.fill('#activityMemory', '爱喝柠檬茶')
    await a.click('#saveMemory')
    await a.waitForFunction(() =>
      document.querySelector('#toast').textContent.includes('笔记已保存'),
    )
    assert.equal((await api('activities/memory')).notes, '爱喝柠檬茶')
    await a.selectOption('#activityPreset', 'streamer')
    await a.click('#activityStart')
    await a.waitForSelector('[data-role=mind][data-state=running]')
    await a.waitForFunction(() =>
      document.getElementById('receipts').textContent.includes('字幕已展示'),
    )
    await a.selectOption('#activityTarget', 'social')
    await a.fill('#activityMessage', '绕去补给站还能剩几格？')
    await a.click('#sendActivity')
    await a.waitForFunction(
      () =>
        document.getElementById('jobs').textContent.includes('已交付') &&
        document.getElementById('goalText').textContent.includes('补给站'),
    )
    a.once('dialog', (dialog) => dialog.accept('收齐碎片再回港'))
    await a.click('#proposeGoal')
    await a.waitForFunction(() =>
      document
        .getElementById('goalText')
        .textContent.includes('收齐碎片再回港'),
    )
    let continuePause
    const holdPause = new Promise((resolve) => (continuePause = resolve))
    const pauseUrl = '**/api/activities/control'
    await a.route(pauseUrl, async (route) => {
      await holdPause
      await route.continue()
    })
    await a.click('[data-role=focus] [data-op=pause]')
    await a.locator('#delegateStatus').getByText('活动操作处理中').waitFor()
    await a.fill('#taskGoal', '核对本场目标')
    assert(await a.isDisabled('#delegateTask'))
    assert.equal(await a.inputValue('#taskGoal'), '核对本场目标')
    continuePause()
    await a.waitForSelector('[data-role=focus][data-state=paused]')
    await a.unroute(pauseUrl)
    await a.click('#delegateTask')
    await a.waitForFunction(
      () => document.querySelectorAll('#jobs .crewRow').length === 2,
    )
    assert.equal(await a.inputValue('#taskGoal'), '')
    await a.screenshot({ path: 'var/crew.png', fullPage: true })
    await a.setViewportSize({ width: 375, height: 812 })
    await a.screenshot({ path: 'var/crew-mobile.png', fullPage: true })
    assert(
      await a.evaluate(
        () => document.documentElement.scrollWidth <= innerWidth,
      ),
    )
    await a.setViewportSize({ width: 1440, height: 940 })
    await a.click('#activityStop')
    await a.waitForSelector('#activityStart:visible')
    await a.selectOption('#activityPreset', 'classic')
    console.log('streamer, task, confirmed captions, goal and pause OK')
    await a.click('#activityStart')
    await a.waitForFunction(
      () => document.querySelector('#activityState').textContent === '运行中',
    )
    assert.equal(await a.locator('#activityCards .activityCard').count(), 2)
    await l.waitForFunction(() =>
      document.querySelector('#caption').textContent.includes('飞船'),
    )
    await api('control', { action: 'volume', volume: 0.6 })
    await a.waitForFunction(
      () => document.getElementById('volume').value === '0.6',
    )
    assert.match(await l.locator('#caption').textContent(), /飞船/)
    await api('control', { action: 'volume', volume: 0.85 })
    await a.click('[data-role=game] [data-op=pause]')
    await a.waitForSelector('[data-role=game][data-state=paused]')
    await a.fill('#activityMessage', '看看战报')
    await a.click('#sendActivity')
    await l.waitForFunction(() =>
      document.querySelector('#caption').textContent.includes('留意'),
    )
    await a.waitForFunction(() =>
      document.querySelector('#activityLines').textContent.includes('留意'),
    )
    await a.click('[data-role=game] [data-op=resume]')
    await a.locator('#toast').waitFor({ state: 'hidden' })
    await a.screenshot({ path: 'var/activities.png', fullPage: true })
    await a.setViewportSize({ width: 375, height: 812 })
    await a.screenshot({ path: 'var/activities-mobile.png', fullPage: true })
    assert(
      await a.evaluate(
        () => document.documentElement.scrollWidth <= innerWidth,
      ),
    )
    await a.setViewportSize({ width: 1440, height: 940 })
    await a.click('#activityStop')
    await l.waitForFunction(
      () => !document.querySelector('#caption').textContent,
    )
    await a.waitForFunction(
      () => document.querySelector('#activityState').textContent === '未启动',
    )
    console.log('activity director OK')
    await a.click('[data-page=plugins]')
    const plugin = (id) => a.click(`[data-plugin="${id}"]`)
    const verify = (id, state) =>
      a.waitForFunction(
        ([key, value]) =>
          document.getElementById('pluginId').textContent === key &&
          document.getElementById('pluginStatus').dataset.state === value,
        [id, state],
      )
    const toggle = async () => {
      await a.click('#togglePlugin')
      await a.click('#confirmChange')
    }
    await verify('tools', 'active')
    const beforeTools = (await api('state')).tools.map((t) => t.name).sort()
    assert(beforeTools.includes('ui.music.request'))
    await a.locator('#pluginWires path').first().waitFor({ state: 'attached' })
    assert.equal(
      await a.locator('#pluginList button').count(),
      (await api('plugins')).items.length,
    )
    await a.screenshot({ path: 'var/plugins.png', fullPage: true })
    await a.click('#togglePlugin')
    assert((await a.textContent('#changeImpact')).includes('组件工具'))
    await a.click('#cancelChange')
    await verify('tools', 'active')
    await toggle()
    await verify('tools', 'disabled')
    assert.equal((await api('state')).tools.length, 0)
    await a.click('[data-target="component-tools"]')
    await verify('component-tools', 'waiting')
    assert((await a.textContent('#pluginProblem')).includes('工具目录'))
    await a.click('[data-target=tools]')
    await toggle()
    await verify('tools', 'active')
    assert.deepEqual(
      (await api('state')).tools.map((t) => t.name).sort(),
      beforeTools,
    )
    await a.fill('#pluginSearch', 'live')
    await verify('live', 'active')
    for (const key of ['rehearsal', 'default']) {
      await a.selectOption('#pluginVariant', key)
      await a.click('#applyVariant')
      await a.click('#confirmChange')
      await a.waitForFunction(
        (disabled) =>
          !document.querySelector('#platform option[value=bilibili]') ===
          disabled,
        key === 'rehearsal',
      )
    }
    await a.fill('#pluginSearch', '')
    await plugin('gateway')
    assert(await a.isHidden('#togglePlugin'))
    await plugin('voice')
    await toggle()
    await verify('voice', 'disabled')
    await a.selectOption('#pluginFilter', 'waiting')
    await plugin('broadcast')
    await verify('broadcast', 'waiting')
    await a.click('[data-target=voice]')
    await toggle()
    await verify('voice', 'active')
    await plugin('tools')
    await a.setViewportSize({ width: 375, height: 812 })
    await a.screenshot({ path: 'var/plugins-mobile.png', fullPage: true })
    await a.selectOption('#pickPlugin', 'lip-sync')
    await verify('lip-sync', 'active')
    assert(
      await a.evaluate(
        () => document.documentElement.scrollWidth <= innerWidth,
      ),
    )
    await a.setViewportSize({ width: 1440, height: 940 })
    await a.click('[data-page=studio]')
    console.log(
      'plugin graph, confirmation, live implementations, dependency recovery and mobile OK',
    )
    await a.click('#joinButton')
    await a.fill('#message', '飞娜，晚上好呀！')
    await a.click('#emit')
    await l.getByText('飞娜，晚上好呀！').waitFor()
    await a.selectOption('#kind', 'gift')
    await a.fill('#message', '星星 × 3')
    await a.click('#emit')
    await r.getByText('送出 星星 × 3').waitFor()
    assert(
      await l.evaluate(() => {
        const rect = (s) => document.querySelector(s).getBoundingClientRect()
        return (
          rect('.entry.event-chat').height < rect('.widget.chat').height / 3 &&
          rect('.frame').bottom < rect('.clock').top &&
          rect('.frame').right + 10 < rect('.widget.chat').left &&
          getComputedStyle(document.querySelector('.frame'), ':before')
            .content === 'none' &&
          getComputedStyle(document.querySelector('.frame')).backgroundColor ===
            'rgba(0, 0, 0, 0)' &&
          rect('.widget.chat').bottom < rect('.music').top
        )
      }),
    )
    await l.screenshot({ path: 'var/overlay.png', omitBackground: true })
    await a.selectOption('#theme', 'ice')
    await a.click('#save')
    await l.locator('#stage[data-theme=ice]').waitFor()
    await l.screenshot({ path: 'var/ice.png', omitBackground: true })
    await a.selectOption('#theme', 'sky')
    await a.click('#save')
    await l.locator('#stage[data-theme=sky]').waitFor()
    const box = await a.locator('.clock').boundingBox()
    await a.mouse.move(box.x + 20, box.y + 12)
    await a.mouse.down()
    await a.mouse.move(box.x + 80, box.y - 50, { steps: 6 })
    await a.mouse.up()
    await a.locator('.clock .resize').press('ArrowRight')
    await a.click('[data-add=dice]')
    await a.click('[data-add=timer]')
    await a.click('#save')
    await r.locator('.dice').waitFor()
    const layout = (await api('settings')).current.layout
    assert(layout.items.find((i) => i.kind === 'clock').x > 0.075)
    assert(layout.items.find((i) => i.kind === 'clock').scale > 1)
    console.log('events, layout OK')
    const call = (name, args = {}) => api('invoke/' + name, { arguments: args })
    assert((await call('ui.dice.roll')).result.value > 0)
    await call('ui.timer.start', { seconds: 10 })
    await r.getByText('00:10').waitFor()
    await call('avatar.perform', { mood: 'happy', gesture: 'nod' })
    await call('avatar.reset')
    await api('settings/avatar', { driver: 'tha', blink: false }, 'PUT')
    const pixels = () =>
      Array.from(
        document
          .querySelector('canvas')
          .getContext('2d')
          .getImageData(235, 153, 23, 16).data,
      )
    await v.waitForTimeout(250)
    const rest = await v.evaluate(pixels)
    await a.click('#preview')
    await a.waitForFunction(
      () => document.querySelector('#sample').duration > 0,
    )
    assert.equal((await api('state')).playback.phase, 'idle')
    await a.click('#say')
    await a.getByText('播出中', { exact: true }).waitFor()
    await l.locator('#caption').waitFor()
    await v.waitForFunction(
      (rest) => {
        const px = document
          .querySelector('canvas')
          .getContext('2d')
          .getImageData(235, 153, 23, 16).data
        return (
          rest.filter((value, i) => Math.abs(value - px[i]) > 20).length > 22
        )
      },
      rest,
      { timeout: 4000 },
    )
    await a.click('#pause')
    await a.getByText('已暂停', { exact: true }).waitFor()
    await a.fill('#script', '这条可以删除')
    await a.click('#enqueue')
    await a.fill('#script', '第二句排队播报，现在应该可以听见了。')
    await a.click('#enqueue')
    await a.locator('#pending li').nth(1).waitFor()
    await a.locator('#pending button').first().click()
    await a
      .getByText('这条可以删除', { exact: true })
      .waitFor({ state: 'detached' })
    const queued = (await api('state')).queue.items
    assert.equal(queued.length, 1)
    assert.equal((await api('state')).playback.phase, 'paused')
    await v.waitForFunction(
      (rest) => {
        const px = document
          .querySelector('canvas')
          .getContext('2d')
          .getImageData(235, 153, 23, 16).data
        return (
          rest.filter((value, i) => Math.abs(value - px[i]) > 20).length < 6
        )
      },
      rest,
      { timeout: 2500 },
    )
    await a.click('#pause')
    await a.getByText('播出中', { exact: true }).waitFor()
    await l
      .getByText('第二句排队播报，现在应该可以听见了。', { exact: true })
      .waitFor({ timeout: 15000 })
    assert.equal((await api('state')).playback.id, queued[0].id)
    await a.click('#enqueue')
    await a.locator('#pending li').waitFor()
    await a.click('#stop')
    await a.locator('#upcoming').waitFor({ state: 'hidden' })
    console.log('queued speech, pause, remove, advance and clear OK')
    await a.getByText('空闲', { exact: true }).waitFor()
    console.log('preview, voice, pause/resume/stop OK')
    await a.click('[data-page=sound]')
    await a
      .frameLocator('#monitor')
      .locator('canvas[data-driver=tha]')
      .waitFor()
    await a.locator('#intensity').press('ArrowLeft')
    assert.equal(
      await a.locator('#intensity').getAttribute('aria-valuetext'),
      '80%',
    )
    await a.locator('#intensity').press('ArrowRight')
    await a.evaluate(() => {
      Object.defineProperty(navigator, 'clipboard', {
        value: {
          writeText: async (text) => {
            window.copied = text
          },
        },
      })
    })
    for (const [key, port] of [
      ['avatarURL', 2],
      ['overlayURL', 1],
    ]) {
      await a.click(`[data-copy=${key}]`)
      assert.equal(await a.evaluate(() => window.copied), url(port))
    }
    await a.click('#emotions [data-choice=happy]')
    assert.equal(
      await a.locator('#emotions [aria-pressed=true]').textContent(),
      '开心',
    )
    await a.locator('#toast').waitFor({ state: 'hidden' })
    await a.click('#perform')
    await a.mouse.move(0, 0)
    await a.screenshot({ path: 'var/sound.png', fullPage: true })
    await a.selectOption('#driver', 'puppet')
    await a.click('#appearance button')
    await v.locator('canvas[data-driver=puppet]').waitFor()
    await a.click('[data-page=tools]')
    await a.waitForFunction(
      async () =>
        (await (await fetch('/api/state')).json()).avatar.viewers === 1,
    )
    await a.click('[data-page=sound]')
    await a.waitForFunction(
      async () =>
        (await (await fetch('/api/state')).json()).avatar.viewers === 2,
    )
    await a.click('[data-page=tools]')
    await a.selectOption('#tool', 'avatar.perform')
    await a.fill('#args', '{"mood":"happy"}')
    await a.locator('#toolRules summary').click()
    await a.fill('#parallel', '4')
    const originalRules = (await api('state')).execution.rules
    await api(
      'settings/tools',
      {
        ...originalRules,
        overrides: {
          ...originalRules.overrides,
          'system.time': { access: 'manual' },
        },
      },
      'PUT',
    )
    await a.waitForFunction(
      () =>
        !Array.from(document.querySelector('#proposalTool').options).some(
          (option) => option.value === 'system.time',
        ),
    )
    assert.equal(await a.inputValue('#args'), '{"mood":"happy"}')
    assert.equal(await a.inputValue('#parallel'), '4')
    await api('settings/tools', { ...originalRules, limit: 9 }, 'PUT')
    await a.locator('#policyChange').waitFor()
    assert(await a.isDisabled('#applyPolicy'))
    assert.equal(await a.inputValue('#parallel'), '4')
    await api('settings/tools', originalRules, 'PUT')
    await a.locator('#policyChange').waitFor({ state: 'hidden' })
    await a.locator('#toolRules summary').click()
    const clip = await fetch(url(0) + 'api/preview', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ text: '测试本地素材和点歌队列。' }),
    })
    await a.setInputFiles('#file', {
      name: '海风.wav',
      mimeType: 'audio/wav',
      buffer: Buffer.from(await clip.arrayBuffer()),
    })
    await a.click('#upload button')
    await a.locator('#tracks button').first().click()
    await r.getByText('海风', { exact: true }).waitFor()
    console.log('shared renderer and music OK')
    await a.click('[data-page=studio]')
    await a.locator('.widget.music').hover()
    await a.locator('.widget.music .remove').click()
    await a.click('#save')
    await l.locator('.widget.music').waitFor({ state: 'detached' })
    await a.waitForFunction(
      async () =>
        !(await (await fetch('/api/state')).json()).tools.some((t) =>
          t.name.startsWith('ui.music.'),
        ),
    )
    await a.click('[data-add=music]')
    await a.click('#save')
    await l.locator('.widget.music').waitFor()
    await a.selectOption('#kind', 'chat')
    await a.fill('#message', '点歌 海风')
    await a.click('#emit')
    await l
      .locator('.music strong')
      .getByText('海风', { exact: true })
      .waitFor()
    await a.click('#leave')
    await l.getByText('等待点歌').waitFor()
    assert.equal(await l.locator('.entry').count(), 0)
    console.log('widget lifecycle, song request and session reset OK')
    await a.click('[data-page=settings]')
    await a.fill('#name', '小飞娜')
    await a.click('#profile')
    await a.getByText('角色已保存').waitFor()
    await a.selectOption('#textProvider', 'custom')
    await a.locator('#text input').first().fill(process.env.TEST_MODEL_URL)
    await a.click('#text button')
    await a.waitForFunction(
      () => document.querySelector('#toast').textContent !== '角色已保存',
      null,
      { timeout: 20000 },
    )
    assert.equal(await a.locator('#toast').textContent(), '服务配置已保存')
    await a.selectOption('#embeddingProvider', 'compatible')
    const embedding = a.locator('#embedding')
    await embedding.getByLabel('服务地址').fill(process.env.TEST_MODEL_URL)
    await embedding.getByLabel('向量维度（可选）').fill('2')
    const savedEmbedding = a.waitForResponse(
      (response) =>
        response.url().endsWith('/api/settings/embedding') && response.ok(),
    )
    await embedding.getByRole('button', { name: '保存配置' }).click()
    await savedEmbedding
    await embedding.getByLabel('向量测试文本').fill('星图\n起飞')
    await embedding.getByRole('button', { name: '测试向量生成' }).click()
    await embedding.getByText('生成 2 条向量，每条 2 维').waitFor()
    console.log('embedding settings and batch generation OK')
    await a.getByText('服务配置已保存').waitFor()
    await a.click('[data-page=activities]')
    await a.selectOption('#activityMode', 'model')
    await a.fill('#activityGoal', '读取当地时间')
    await a.click('#activityPermissions summary')
    await a.check('#gameTools input[value="system.time"]')
    await a.fill('#hostModel', 'fixture-host')
    await a.fill('#gameModel', 'fixture-game')
    await a.check('#activitySpeak')
    await a.click('#activityStart')
    await l.waitForFunction(() =>
      document.querySelector('#caption').textContent.includes('时间核对完成'),
    )
    await a.waitForFunction(() =>
      document
        .querySelector('#activityLines')
        .textContent.includes('时钟已同步'),
    )
    const activeShow = await api('activities')
    assert.equal(activeShow.activities.game.state, 'finished')
    assert.equal(activeShow.activities.host.state, 'running')
    assert.equal(
      activeShow.lines.filter((line) => line.source === 'host').length,
      1,
    )
    await a.click('#activityStop')
    await a.waitForSelector('#activityStart:visible')
    await a.click('[data-page=settings]')
    console.log(
      'local model, scoped tools, private report and host playback OK',
    )
    await a.fill('#question', '取消测试')
    await a.click('#generate')
    await a.locator('#answer').getByText('本地模型', { exact: true }).waitFor()
    await a.click('#cancelGeneration')
    await a.getByText('已取消生成', { exact: true }).waitFor()
    assert(await a.locator('#transfer').isHidden())
    await a.fill('#question', '这是本地测试')
    await a.selectOption('#proposalTool', 'system.time')
    await a.click('#generate')
    await a
      .locator('#proposals')
      .getByText(/system.time/)
      .waitFor()
    assert(await a.locator('#transfer').isHidden())
    await a.selectOption('#proposalTool', '')
    await a.uncheck('#streaming')
    await a.click('#generate')
    await a.getByText('本地模型已响应', { exact: true }).waitFor()
    await a.check('#streaming')
    console.log('stream cancellation, tool proposal and blocking mode OK')
    await a.click('#generate')
    await a.getByText('本地模型已响应', { exact: true }).waitFor()
    await a.click('#transfer')
    assert.equal(await a.inputValue('#script'), '本地模型已响应')
    await a.click('[data-page=settings]')
    await a.selectOption('#voiceProvider', 'tone')
    await a.click('#voice button')
    await a.waitForFunction(
      async () =>
        (await (await fetch('/api/settings')).json()).current.voice.provider ===
        'tone',
    )
    await a.getByText('服务配置已保存').waitFor()
    await a.reload()
    await a.waitForFunction(
      () => document.querySelector('#name').value === '小飞娜',
    )
    assert.equal(await a.inputValue('#voiceProvider'), 'tone')
    await a.click('#settings details:has(#picture) summary')
    await a.setInputFiles('#picture', 'var/portrait.png')
    await a.fill(
      '#schema',
      JSON.stringify({
        type: 'object',
        properties: { ok: { type: 'boolean' } },
        required: ['ok'],
        additionalProperties: false,
      }),
    )
    await a.fill('#question', '看图')
    await a.click('#generate')
    await a
      .locator('#answer')
      .getByText('{"ok":true}', { exact: true })
      .waitFor()
    assert(await a.isHidden('#transfer'))
    const previous = (await api('settings')).current.text
    const alternate = {
      provider: previous.provider,
      url: previous.url,
      model: 'second-local',
    }
    await api('settings/text', alternate, 'PUT')
    await a.click('#generate')
    await a.getByText(/模型配置已在其他窗口变更/).waitFor()
    await a.fill('#feedback', '[]')
    await a.locator('#text input').nth(1).fill(alternate.model)
    await a.click('#text button')
    await a.getByText('服务配置已保存').waitFor()
    assert.equal(await a.inputValue('#picture'), '')
    assert.equal(await a.inputValue('#feedback'), '')
    console.log('stale model target rejected, previous attachments cleared OK')
    await a.selectOption('#voiceProvider', 'compatible')
    await a.locator('#voice input').first().fill(process.env.TEST_MODEL_URL)
    await a.locator('#voice summary').click()
    await a.check('#option_streaming')
    await a.check('#option_prefetch')
    await a.fill('#favorites', 'demo1\ndemo2')
    await a.click('#voice button')
    await a.waitForFunction(
      async () =>
        (await (await fetch('/api/settings')).json()).current.voice.streaming,
    )
    await a.click('[data-page=studio]')
    await a.click('#say')
    await a
      .waitForFunction(
        () => document.getElementById('phase').textContent === '播出中',
        null,
        { timeout: 7000 },
      )
      .catch(async (e) => {
        console.log(
          'playback',
          (await api('state')).playback,
          await a.locator('#toast').textContent(),
        )
        throw e
      })
    assert((await api('state')).playback.streaming)
    await a.click('#pause')
    await a.getByText('已暂停', { exact: true }).waitFor()
    const paused = (await api('state')).playback.position
    assert.equal(
      (await fetch(process.env.TEST_MODEL_URL + '/release')).status,
      204,
    )
    assert.equal((await api('state')).playback.position, paused)
    await a.click('#pause')
    await a.getByText('播出中', { exact: true }).waitFor()
    await a.waitForFunction(
      () => document.getElementById('phase').textContent === '空闲',
    )
    console.log(
      'local picture, schema and playback before end of audio stream OK',
    )
    await a.click('#inspector summary')
    await a.selectOption('#instance', 'timer')
    await a.click('#duplicate')
    await a.fill('#sceneName', '放松时间')
    await api(
      'settings/scenes',
      { layouts: { 另一个场景: { items: [] } } },
      'PUT',
    )
    await a.click('#storeScene')
    await a.getByText(/场景库刚刚有变动/).waitFor()
    assert.equal(await a.locator('.widget.timer').count(), 2)
    await a.click('#storeScene')
    await a.waitForFunction(
      () => document.getElementById('sceneList').value === '放松时间',
    )
    await a.click('#undo')
    assert.equal(await a.locator('.widget.timer').count(), 1)
    assert.equal(await a.locator('#sceneList option').count(), 2)
    await a.click('#loadScene')
    assert.equal(await a.locator('.widget.timer').count(), 2)
    assert.equal(await l.locator('.widget.timer').count(), 1)
    await a.selectOption('#instance', 'chat')
    await a.fill('#widgetLabel', '午后茶话会')
    await a.locator('#widgetLabel').blur()
    await a.click('#save')
    await r.getByText('午后茶话会').waitFor()
    await a.waitForFunction(async () =>
      (await (await fetch('/api/state')).json()).tools.some(
        (t) => t.name === 'ui.timer_2.start',
      ),
    )
    await call('ui.timer_2.start', { seconds: 47 })
    await r.locator('[data-instance=timer_2]').getByText('00:47').waitFor()
    assert.notEqual(
      await r.locator('[data-instance=timer] .value').textContent(),
      '00:47',
    )
    await a.click('[data-page=tools]')
    await a.selectOption('#tool', 'system.time')
    await a.click('#toolRules summary')
    await a.selectOption('#access', 'disabled')
    await a.click('#applyPolicy')
    await a.waitForFunction(() => document.getElementById('call').disabled)
    await assert.rejects(() => call('system.time'))
    await a.selectOption('#access', 'manual')
    await a.click('#applyPolicy')
    await a.waitForFunction(() => !document.getElementById('call').disabled)
    assert((await call('system.time')).result.local)
    assert.equal(
      await a.locator('#proposalTool option[value="system.time"]').count(),
      0,
    )
    console.log('scenes, independent timer instances and tool permissions OK')
    await a.click('[data-page=studio]')
    const testPortrait = await browser.newPage()
    await testPortrait.addInitScript(() => {
      const decode = window.createImageBitmap
      window.createImageBitmap = async (...args) => {
        await new Promise((resolve) => setTimeout(resolve, 46))
        return decode(...args)
      }
      const draw = CanvasRenderingContext2D.prototype.drawImage
      window.pngDraws = 0
      CanvasRenderingContext2D.prototype.drawImage = function (image, ...args) {
        if (image instanceof ImageBitmap) window.pngDraws++
        return draw.call(this, image, ...args)
      }
    })
    let portraitSocket
    await testPortrait.routeWebSocket('**/stream', (socket) => {
      portraitSocket = socket
      socket.send(JSON.stringify({ type: 'mount', module: 'png.js' }))
    })
    await testPortrait.route('**/avatar/fixture.js', (route) =>
      route.fulfill({
        contentType: 'application/javascript',
        body: `export function mount(canvas) {
        return { frame(packet) { canvas.dataset.driver = packet.data.driver } }
      }`,
      }),
    )
    await testPortrait.goto(url(2))
    await testPortrait.locator('canvas').waitFor()
    const png = await testPortrait.evaluate(() => {
      const c = document.createElement('canvas')
      c.width = c.height = 1
      return c.toDataURL().split(',')[1]
    })
    const frame = Buffer.concat([
      Buffer.from([100]),
      Buffer.from(png, 'base64'),
    ])
    for (let index = 0; index < 15; index++) {
      portraitSocket.send(frame)
      await new Promise((resolve) => setTimeout(resolve, 12))
      if (index === 10)
        assert(await testPortrait.evaluate(() => window.pngDraws > 0))
    }
    portraitSocket.send(JSON.stringify({ type: 'mount', module: 'fixture.js' }))
    portraitSocket.send(
      JSON.stringify({ type: 'frame', scale: 1, data: { driver: 'fixture' } }),
    )
    await testPortrait.locator('canvas[data-driver=fixture]').waitFor()
    await testPortrait.waitForTimeout(70)
    assert.equal(
      await testPortrait.locator('canvas[data-driver=tha]').count(),
      0,
    )
    await testPortrait.close()

    await a.locator('.widget.frame').first().focus()
    await a.selectOption('#gameSource', 'desktop')
    await a.click('[data-add=avatar]')
    await a.click('#save')
    await l.locator('.avatarPicture').waitFor()
    await l
      .frameLocator('.avatarPicture')
      .locator('canvas[data-driver=puppet]')
      .waitFor()
    await l.locator('.gameStatus').getByText('等待游戏画面').waitFor()
    const capture = await browser.newPage()
    await capture.addInitScript(() => {
      navigator.mediaDevices.getDisplayMedia = async () => {
        const target = document.createElement('canvas')
        target.width = 480
        target.height = 270
        const c = target.getContext('2d')
        c.fillStyle = '#02b950'
        c.fillRect(0, 0, 480, 270)
        const stream = target.captureStream(20)
        const timer = setInterval(() => c.fillRect(0, 0, 480, 270), 50)
        window.addEventListener('pagehide', () => clearInterval(timer), {
          once: true,
        })
        return stream
      }
    })
    await capture.goto(url(0) + 'capture.html')
    await capture.click('#captureStart')
    for (const viewer of [a, l]) {
      await viewer.locator('.frame .gamePicture:visible').waitFor()
      await viewer.waitForFunction(
        () => document.querySelector('.gamePicture').naturalWidth === 480,
      )
    }
    assert.deepEqual(
      await a
        .locator('.frame')
        .first()
        .evaluate((el) => [el.style.left, el.style.top, el.style.transform]),
      await l
        .locator('.frame')
        .first()
        .evaluate((el) => [el.style.left, el.style.top, el.style.transform]),
    )
    await capture.click('#captureStop')
    await l.locator('.gameStatus').getByText('游戏画面已断开').waitFor()
    await capture.click('#captureStart')
    await l.locator('.frame .gamePicture:visible').waitFor()
    await capture.close()
    await l.locator('.gameStatus').getByText('游戏画面已断开').waitFor()
    console.log(
      'portrait driver switch, slow decoding, and game capture composition OK',
    )
    await a.click('[data-add=fixture]')
    await a.locator('.widget.fixture').getByText('待调用').waitFor()
    await a.click('#save')
    await l.locator('.widget.fixture').waitFor()
    await a.waitForFunction(async () =>
      (await (await fetch('/api/state')).json()).tools.some(
        (tool) => tool.name === 'ui.fixture.ping',
      ),
    )
    assert.deepEqual((await call('ui.fixture.ping')).result, { ok: true })
    await l.locator('.widget.fixture').getByText('已调用').waitFor()
    await a.locator('.widget.fixture').focus()
    await a.locator('.widget.fixture .remove').click()
    await a.click('#save')
    await l.locator('.widget.fixture').waitFor({ state: 'detached' })
    await a.waitForFunction(
      async () =>
        !(await (await fetch('/api/state')).json()).tools.some(
          (tool) => tool.name === 'ui.fixture.ping',
        ),
    )
    console.log(
      'registered widget mounts in both pages and withdraws its tool OK',
    )
    await a.setViewportSize({ width: 375, height: 812 })
    await a.screenshot({ path: 'var/mobile.png', fullPage: true })
    for (const section of ['tools', 'sound', 'settings', 'plugins', 'studio']) {
      await a.click(`[data-page=${section}]`)
      assert(
        await a.evaluate(
          () => document.documentElement.scrollWidth <= innerWidth,
        ),
        section,
      )
    }
    assert(await a.evaluate(() => document.body.scrollWidth <= innerWidth))
    const touch = await browser.newPage({
      hasTouch: true,
      viewport: { width: 375, height: 812 },
    })
    await touch.goto(url(0))
    const touchRemove = touch.locator('.music .remove')
    assert.equal(
      await touchRemove.evaluate((e) => getComputedStyle(e).pointerEvents),
      'none',
    )
    await touch.locator('.widget.music').tap()
    assert.equal(
      await touchRemove.evaluate((e) => getComputedStyle(e).pointerEvents),
      'auto',
    )
    await touchRemove.tap()
    assert.equal(await touch.locator('.widget.music').count(), 0)
    await touch.tap('#undo')
    await touch.locator('.widget.music').waitFor()
    await touch.close()
    await l.close()
    await a.waitForFunction(
      async () => (await (await fetch('/api/state')).json()).screens === 1,
    )
    assert((await call('ui.dice.roll')).result.value > 0)
    await r.close()
    await a.waitForFunction(
      async () =>
        !(await (await fetch('/api/state')).json()).tools.some((t) =>
          t.name.startsWith('ui.'),
        ),
    )
    assert.equal(await a.locator('#toast.error:not([hidden])').count(), 0)
    await Promise.all([a.close(), v.close()])
    assert.deepEqual(errors, [])
    console.log('BROWSER OK')
  } finally {
    await browser.close()
  }
})().catch((e) => {
  console.error(e)
  process.exitCode = 1
})
