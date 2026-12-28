// Run against a local workbench with the local language service stopped.
import assert from 'node:assert/strict'
import {chromium} from 'playwright-core'

const base=new URL(process.env.WORKBENCH_URL || 'http://127.0.0.1:8024')
assert.ok(['localhost','127.0.0.1'].includes(base.hostname))
const browser=await chromium.launch({channel:process.env.BROWSER_CHANNEL || 'chrome'})
const page=await browser.newPage({viewport:{width:390,height:844}})
const errors=[]
page.on('pageerror',err=>errors.push(err.message))
page.on('dialog',d=>d.accept())
await page.route('**/*',route=>new URL(route.request().url()).origin===base.origin?route.continue():route.abort())
const click=name=>page.getByRole('button',{name,exact:true}).click()
const fill=(name,value)=>page.getByLabel(name,{exact:true}).fill(value)
try {
  await page.goto(new URL('/#assistant',base).href)
  await page.getByText('本地服务在线',{exact:true}).waitFor({state:'attached'})
  await click('MDT 会诊')
  await fill('临床科资料','模拟记录，取材日期 2026-01-02，标本号 S01，TSH 2.5 mIU/L。')
  await fill('病理科资料','模拟记录，接收日期 2026-01-03，标本号 S01。')
  await fill('会诊问题','核对标本号、取材到接收相隔几天和 TSH。')
  await click('开始会诊')
  const report=page.locator('.case-result')
  await report.waitFor({timeout:60000})
  assert.match(await report.locator('.case-verdict').innerText(),/暂停导出.*连续两次未响应/s)
  assert.match(await report.innerText(),/2\.5|相隔 1 天/)
  await report.locator('.case-agenda > details > summary').click()
  await report.locator('.case-performance summary').click()
  const trace=report.locator('.case-trace')
  const text=await trace.innerText()
  assert.match(text,/模型请求 2\/32 次/)
  assert.match(text,/重试共 1 次/)
  assert.doesNotMatch(text,/S01|TSH|模拟记录/)
  const id=text.match(/追踪号 ([a-f0-9]{16})/)[1]
  assert.ok(await trace.evaluate(e=>e.scrollWidth<=e.clientWidth+1))
  await fill('助手任务','这次为什么降级了？')
  await click('追问')
  const reply=await page.locator('.case-reply').innerText()
  assert.ok(reply.includes(id))
  assert.match(reply,/连续两次未响应/)
  assert.deepEqual(errors,[])
  console.log('PASS offline model, one retry, partial evidence, export blocked, private trace and follow-up')
} finally {await browser.close()}
