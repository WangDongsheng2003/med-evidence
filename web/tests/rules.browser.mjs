// Run against a local workbench after building the frontend.
import assert from 'node:assert/strict'
import { fileURLToPath } from 'node:url'
import { chromium } from 'playwright-core'

const base = new URL(process.env.WORKBENCH_URL || 'http://127.0.0.1:8000')
assert.ok(['127.0.0.1', 'localhost'].includes(base.hostname))
const browser = await chromium.launch({ channel: process.env.BROWSER_CHANNEL || 'chrome' })
try {
  const page = await browser.newPage()
  page.setDefaultTimeout(8000)
  const errors = []
  page.on('pageerror', error => errors.push(error.message))
  await page.route('**/*', route => {
    const request = route.request()
    if (new URL(request.url()).origin === base.origin && request.method() === 'GET') return route.continue()
    errors.push(request.method())
    return route.abort()
  })
  await page.goto(new URL('#ultrasound', base).href)
  const click = name => page.getByRole('button', {name, exact:true}).click()
  const panel = page.getByRole('region', {name:'C-TIRADS 规则核对'})
  const status = text => panel.getByRole('status').filter({hasText:text}).waitFor()
  const photo = page.getByLabel('选择超声图片')
  const path = fileURLToPath(new URL('../../examples/mask.png', import.meta.url))
  await click('C-TIRADS 核对')
  await status('暂不计分')
  await page.getByLabel('适用情况').selectOption('ordinary')
  await click('试用示例')
  await status('4B')
  const micro = panel.getByRole('group', {name:'微钙化'})
  await micro.getByRole('button', {name:'否'}).click()
  await status('0 分')
  await click('退出示例')
  await status('还有 6 项')
  for (let i = 0; i < 2; i++) {
    await click('试用示例')
    await status('4B')
    await photo.setInputFiles(path)
    await status('暂不计分')
    assert.equal(await panel.count(), 1)
  }
  await page.setViewportSize({width:360, height:800})
  await click('试用示例')
  await status('4B')
  assert.ok(await panel.evaluate(el => el.scrollWidth <= el.clientWidth))
  await click('移除图片')
  await status('暂不计分')
  assert.deepEqual(errors, [])
  console.log('Rule panel OK')
} finally {
  await browser.close()
}
