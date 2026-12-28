// Exercise a real reconnect, then persist a bounded thread using synthetic text only.
import assert from 'node:assert/strict'
import {chromium} from 'playwright-core'

const base=new URL(process.env.WORKBENCH_URL || 'http://127.0.0.1:8024')
assert.ok(['127.0.0.1','localhost'].includes(base.hostname))
const browser=await chromium.launch({channel:process.env.BROWSER_CHANNEL || 'chrome'})
const page=await browser.newPage({viewport:{width:1260,height:850}})
const errors=[],calls=[]
const label=name=>page.getByLabel(name,{exact:true})
const button=name=>page.getByRole('button',{name,exact:true})
const result=page.locator('.case-result')
const click=name=>button(name).click()
page.on('pageerror',e=>errors.push(e.message))
page.on('dialog',d=>d.accept())
await page.route('**/*',route=>{
  const req=route.request(),url=new URL(req.url())
  if (url.origin!==base.origin) return route.abort()
  if (req.method()==='POST') calls.push(url.pathname)
  return route.continue()
})
async function ask(question) {
  const replies=page.locator('.case-reply')
  const index=await replies.count()
  await label('助手任务').fill(question)
  await click('追问')
  await replies.nth(index).waitFor()
  return replies.nth(index).innerText()
}
async function save() {
  await click('保存病例')
  await click('保存到本机')
  await result.getByText('已保存至任务历史 · V1',{exact:true}).waitFor()
}
async function restore() {
  await page.reload()
  await page.getByText('本地服务在线',{exact:true}).waitFor({state:'attached'})
  await click('任务历史')
  await page.locator('.task-list summary').first().click()
  assert.equal(await page.locator('.task-version').count(),1)
  await click('查看记录')
  await click('恢复会诊')
  await page.getByText(/已恢复病例文字/).waitFor()
}
try {
  await page.goto(new URL('/#assistant',base).href)
  await page.getByText('本地服务在线',{exact:true}).waitFor({state:'attached'})
  await click('MDT 会诊')
  await label('临床科资料').fill('模拟取材记录，标本号 S07，取材日期 2026-03-01。')
  await label('病理科资料').fill('模拟病理登记，标本号 S07，接收日期 2026-03-04。')
  await label('会诊问题').fill('核对标本号，取材到接收相隔几天？')
  await click('开始会诊')
  await page.getByLabel('会诊进度').getByText('会诊已启动',{exact:true}).first().waitFor({state:'attached'})
  await click('暂停会诊')
  await button('继续会诊').waitFor()
  await page.reload()
  await click('恢复中断会诊')
  await result.waitFor({timeout:180000})
  assert.match(await label('本次回答').innerText(),/相隔 3 天/)
  assert.equal(calls.filter(p=>p==='/assistant/mdt').length,1)
  assert.equal(calls.filter(p=>p==='/assistant/mdt/reconnect').length,1)
  console.log('Resumed the original worker after reload.')
  await save()
  for (let i=0;i<6;i++) await ask('请核对日期，第 '+(i+1)+' 次。')
  await ask('取材到接收相隔几天？')
  await save()
  await restore()
  assert.match(await ask('上次问了什么？'),/共 7 次追问/)
  assert.match(await ask('刚才的原文呢？'),/标本号 S07/)
  assert.doesNotMatch(await ask('回顾追问'),/第 1 次/)
  await result.locator('.case-recall summary').click()
  assert.match(await result.locator('.case-recall').innerText(),/较早/)
  await page.setViewportSize({width:390,height:844})
  const widths=await result.locator('.case-recall').evaluate(el=>[el,...el.querySelectorAll('*')]
    .filter(n=>n.scrollWidth>n.clientWidth+1).map(n=>[n.tagName,n.clientWidth,n.scrollWidth]))
  assert.deepEqual(widths,[])
  await page.setViewportSize({width:1260,height:850})
  await click('补充会诊')
  await label('病理科资料').fill('模拟病理登记，标本号 S07，接收日期 2026-03-05。')
  await click('开始会诊')
  await result.nth(1).waitFor({timeout:180000})
  assert.match(await ask('和上一版相比有什么变化？'),/上版 2026-03-04，本版 2026-03-05/)
  assert.match(await ask('上次问了什么？'),/共 1 次追问/)
  assert.deepEqual(errors,[])
  console.log('Same-version update, restored references, topic compression and isolated parent comparison OK.')
} catch (error) {
  console.log(calls,errors,(await page.locator('body').innerText()).slice(-380))
  throw error
} finally {await browser.close()}
