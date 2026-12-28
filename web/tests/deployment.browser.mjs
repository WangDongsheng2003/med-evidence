// Inspect readiness in a real workbench. A missing optional service must not hide the library.
import assert from 'node:assert/strict'
import {chromium} from 'playwright-core'

const base = new URL(process.env.WORKBENCH_URL || 'http://127.0.0.1:8024')
assert.ok(['localhost','127.0.0.1'].includes(base.hostname))
const browser=await chromium.launch({channel:process.env.BROWSER_CHANNEL || 'chrome'})
const page=await browser.newPage({viewport:{width:1280,height:850}})
const errors=[]
page.on('pageerror',err=>errors.push(err.message))
await page.route('**/*',route=>new URL(route.request().url()).origin===base.origin?route.continue():route.abort())
try {
  const ready=page.waitForResponse(r=>r.url().endsWith('/health/ready?models=true'))
  await page.goto(new URL('/#assistant',base).href)
  const status=await (await ready).json()
  assert.ok(status.managed && status.index && status.ready)
  assert.equal(status.vision,process.env.EXPECT_VISION==='1')
  await page.getByText('本地服务在线',{exact:true}).waitFor({state:'attached'})
  await page.getByRole('button',{name:'使用指南'}).click()
  const check=page.getByLabel('服务自检')
  const text=await check.innerText()
  assert.ok(text.includes(status.index_note))
  assert.ok(text.includes(status.vision_note))
  assert.ok(text.includes(status.vision?'对话与视觉 · 在线':'对话与视觉 · 未就绪'))
  await page.setViewportSize({width:390,height:820})
  assert.ok(await check.evaluate(el=>el.scrollWidth<=el.clientWidth+1))
  assert.deepEqual(errors,[])
  console.log('PASS managed workbench, readiness details and mobile layout, vision='+status.vision)
} finally { await browser.close() }
