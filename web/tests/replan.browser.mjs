// The broken file and the remaining notes are synthetic. No network beyond the local app.
import assert from 'node:assert/strict'
import {mkdirSync} from 'node:fs'
import {chromium} from 'playwright-core'

const base=new URL(process.env.WORKBENCH_URL || 'http://127.0.0.1:8024')
assert.ok(['127.0.0.1','localhost'].includes(base.hostname))
const browser=await chromium.launch({channel:process.env.BROWSER_CHANNEL || 'chrome'})
const page=await browser.newPage({viewport:{width:1440,height:980}})
const click=name=>page.getByRole('button',{name,exact:true}).click()
const input=name=>page.getByLabel(name,{exact:true})
const errors=[]
let body
page.on('pageerror',e=>errors.push(e.message))
await page.route('**/*',route=>{
  const req=route.request(),url=new URL(req.url())
  if (url.origin!==base.origin) return route.abort()
  if (url.pathname==='/assistant/mdt') body=req.postDataJSON()
  return route.continue()
})
try {
  await page.goto(new URL('/#assistant',base).href)
  await page.getByText('本地服务在线',{exact:true}).waitFor({state:'attached'})
  await click('MDT 会诊')
  await input('临床科资料').fill('模拟送检单。标本号 A1，取材日期 2026-01-08。')
  await input('病理科资料').fill('模拟接收登记。标本号 A1，接收日期 2026-01-09。')
  await input('临床科文档').setInputFiles({name:'private.pdf',mimeType:'application/pdf',buffer:Buffer.from('%PDF-1.7\nbroken')})
  await click('开始会诊')
  const result=page.locator('.case-result')
  await result.or(page.getByRole('alert')).first().waitFor({timeout:200000})
  assert.ok(await result.isVisible(),(await page.getByRole('alert').allTextContents()).join())
  assert.deepEqual(body.unavailable,[{role:'clinical',tool:'document'}])
  assert.doesNotMatch(JSON.stringify(body),/private\.pdf|broken/)
  const assessment=result.locator('.case-assessment')
  assert.match(await assessment.innerText(),/文档摘录未完成/)
  assert.match(await assessment.innerText(),/临床科原文.*A1/)
  await result.locator('.case-agenda > details > summary').click()
  const trace=await result.locator('.case-agenda').innerText()
  assert.match(trace,/重新规划.*同科原文/)
  assert.match(await result.innerText(),/3 个角色 · [23] 轮 · 6 次意见投递/)
  assert.equal(await result.locator(':scope > details').count(),3)
  assert.ok(await result.getByRole('button',{name:'导出会诊草稿'}).isDisabled())
  if (process.env.SAVE_MDT_DEMO==='1') {
    mkdirSync('../local/mdt-demo',{recursive:true})
    await page.locator('.assistant-list').evaluate(el=>{el.style.height='auto'})
    await result.screenshot({path:'../local/mdt-demo/replan.png'})
  }
  await page.setViewportSize({width:390,height:844})
  assert.ok(await assessment.evaluate(el=>el.scrollWidth<=el.clientWidth+1))
  assert.deepEqual(errors,[])
  console.log(trace)
} finally {
  await browser.close()
}
