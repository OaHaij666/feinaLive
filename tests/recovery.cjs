const { chromium } = require('playwright')
const assert = require('node:assert/strict')
const base = Number(process.env.FEINA_TEST_PORT)
if (base !== 19384) throw Error('Use tests/browser.py')
;(async () => {
  const browser = await chromium.launch({ channel: 'msedge' })
  try {
    const errors = []
    const open = async () => {
      const page = await browser.newPage({
        viewport: { width: 1280, height: 850 },
      })
      page.setDefaultTimeout(8500)
      page.on('pageerror', (e) => errors.push(e.message))
      await page.goto(`http://127.0.0.1:${base}/`)
      await page.locator('#repairPlugins').waitFor()
      return page
    }
    const page = await open(),
      other = await open()
    assert.match(await page.textContent('#recoveryTitle'), /插件配置/)
    assert(await page.isDisabled('#togglePlugin'))
    await page.click('#repairPlugins')
    await page.click('#cancelChange')
    await page.click('#repairPlugins')
    await page.click('#confirmChange')
    await page
      .locator('#recoveryTitle')
      .getByText('工作台设置无法载入')
      .waitFor()
    assert.match(await page.textContent('#recoveryReason'), /tools/)
    await page.screenshot({ path: 'var/plugins-recovery.png', fullPage: true })
    await page.click('#repairPlugins')
    await page.click('#confirmChange')
    for (const p of [page, other]) {
      await p.locator('#pluginRecovery').waitFor({ state: 'hidden' })
      await p.locator('#mood option').first().waitFor({ state: 'attached' })
      assert.equal(await p.inputValue('#name'), 'Kept')
      await p.click('[data-page=studio]')
      await p.locator('.clock').waitFor()
    }
    assert.deepEqual(errors, [])
    console.log('RECOVERY OK')
  } finally {
    await browser.close()
  }
})().catch((error) => {
  console.error(error)
  process.exitCode = 1
})
