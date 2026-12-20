// Verify plan preview, mask reuse and isolation without requiring model weights.
import assert from 'node:assert/strict'
import { fileURLToPath } from 'node:url'
import { chromium } from 'playwright-core'

const base = new URL(process.env.WORKBENCH_URL || 'http://127.0.0.1:8000')
assert.ok(['127.0.0.1','localhost'].includes(base.hostname))
const browser = await chromium.launch({channel:process.env.BROWSER_CHANNEL || 'chrome'})
try {
  const page = await browser.newPage()
  page.setDefaultTimeout(8000)
  const errors = [], calls = []
  page.on('pageerror', error => errors.push(error.message))
  await page.route('**/*', route => {
    const request = route.request()
    const url = new URL(request.url())
    if (url.origin !== base.origin) return route.abort()
    if (request.method() === 'POST') {
      calls.push(url.pathname)
      if (!['/ultrasound/plan','/search'].includes(url.pathname)) return route.abort()
    }
    return route.continue()
  })
  await page.goto(new URL('#ultrasound', base).href)
  const click = name => page.getByRole('button', {name,exact:true}).click()
  const path = fileURLToPath(new URL('../../examples/mask.png', import.meta.url))
  const input = page.getByRole('textbox',{name:'影像任务'})
  const output = page.getByRole('region',{name:'影像任务结果'})
  assert.equal(await page.getByRole('button',{name:/C-TIRADS|收起核对/}).count(),0)
  await page.getByLabel('选择超声图片').setInputFiles(path)
  assert.equal(await input.count(),0)
  await click('自定义任务')
  await input.fill('不要分割，只测量大小')
  await click('生成计划')
  await page.getByText('任务禁止自动分割',{exact:false}).waitFor()
  assert.ok(await page.getByRole('button',{name:'执行计划'}).isDisabled())
  await page.getByLabel('选择对应的二值掩膜').setInputFiles(path)
  await click('执行计划')
  await output.getByText('执行摘要').waitFor()
  assert.match(await output.innerText(), /复用掩膜/)
  assert.match(await output.innerText(), /px²/)
  assert.deepEqual(calls, ['/ultrasound/plan'])
  await click('收起自定义')
  await click('一键分析')
  await page.getByRole('status',{name:'影像任务结果'}).getByText(/px²/).waitFor()
  assert.deepEqual(calls, ['/ultrasound/plan'])
  await click('自定义任务')
  await input.fill('只查文献里关于测量的内容')
  await output.waitFor({state:'detached'})
  await click('生成计划')
  await click('执行计划')
  await output.getByText('执行摘要').waitFor()
  assert.doesNotMatch(await output.innerText(), /px²|复用掩膜|\.pdf|第\s*\d+\s*页/i)
  assert.deepEqual(calls, ['/ultrasound/plan','/ultrasound/plan','/search'])
  await page.setViewportSize({width:360,height:800})
  assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= 360))
  await click('移除图片')
  assert.equal(await output.count(), 0)
  assert.deepEqual(errors, [])
  console.log('Image assistant OK')
} finally {
  await browser.close()
}
