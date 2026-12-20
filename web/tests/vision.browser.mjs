// Local transport fixture. It verifies rendering and request isolation, not model accuracy.
import { chromium } from 'playwright-core'
import { fileURLToPath } from 'node:url'
import assert from 'node:assert/strict'

const base = new URL(process.env.WORKBENCH_URL || 'http://127.0.0.1:8000')
assert.ok(['127.0.0.1','localhost'].includes(base.hostname))
const browser = await chromium.launch({channel:process.env.BROWSER_CHANNEL || 'chrome'})
try {
  const page = await browser.newPage()
  page.setDefaultTimeout(8000)
  const errors = [], calls = []
  let ready = false
  page.on('pageerror', error => errors.push(error.message))
  await page.route('**/*', route => {
    const req = route.request()
    const url = new URL(req.url())
    if (url.origin !== base.origin) return route.abort()
    if (url.pathname === '/vision') return route.fulfill({json:{ready,message:'服务离线'}})
    if (url.pathname === '/vision/ask') {
      assert.equal(req.headers()['x-med-evidence'], 'local')
      calls.push(req.postDataJSON())
      return route.fulfill({json:{answer:'测试回复 ' + calls.length, hits:[], lookup:false}})
    }
    if (req.method() !== 'GET') return route.abort()
    return route.continue()
  })
  await page.goto(new URL('#ultrasound',base).href)
  const click = name => page.getByRole('button',{name,exact:true}).click()
  const mask = fileURLToPath(new URL('../../examples/mask.png',import.meta.url))
  const image = page.getByLabel('选择超声图片')
  const input = page.getByLabel('看图问题')
  const ask = async text => {
    const next = calls.length + 1
    await input.fill(text)
    await click('发送')
    await page.getByText('测试回复 ' + next,{exact:true}).waitFor()
  }
  await image.setInputFiles(mask)
  await click('看图提问')
  await page.getByText('服务离线').waitFor()
  assert.equal(await input.count(),0)
  ready = true
  await page.getByRole('dialog').getByRole('button',{name:'重新检查'}).click()
  await input.waitFor()
  assert.equal(calls.length,0)
  await ask('请描述图像')
  assert.equal(calls[0].facts,null)
  assert.equal(calls[0].lookup,false)
  assert.equal(Buffer.from(calls[0].rgb,'base64').length,32*32*3)
  await click('关闭')
  await page.getByLabel('选择对应的二值掩膜').setInputFiles(mask)
  await page.locator('.us-features').waitFor()
  await click('看图提问')
  await page.getByLabel('叠加轮廓').check()
  await page.getByLabel('参考本地文献').check()
  await ask('轮廓')
  assert.deepEqual(calls[1].history,[])
  assert.equal(calls[1].facts.measurement.unit,'px')
  assert.equal(calls[1].lookup,true)
  assert.equal(calls[1].outline,true)
  assert.notEqual(calls[0].rgb,calls[1].rgb)
  await ask('继续说明')
  assert.deepEqual(calls[2].history,[{question:'轮廓',answer:'测试回复 2'}])
  await page.setViewportSize({width:360,height:780})
  assert.ok(await page.locator('dialog').evaluate(el=>el.scrollWidth<=el.clientWidth))
  await click('清空对话')
  assert.equal(await page.getByRole('log').count(),0)
  await click('关闭')
  await click('移除图片')
  assert.equal(await input.count(),0)
  assert.deepEqual(errors,[])
  console.log('Vision chat UI OK')
} finally {
  await browser.close()
}
