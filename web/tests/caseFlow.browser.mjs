// Local-only control of a live stream. Use a synthetic note, never a saved task.
import assert from 'node:assert/strict'
import {mkdirSync} from 'node:fs'
import {chromium} from 'playwright-core'

const base=new URL(process.env.WORKBENCH_URL || 'http://127.0.0.1:8024')
assert.ok(['127.0.0.1','localhost'].includes(base.hostname))
const browser=await chromium.launch({channel:process.env.BROWSER_CHANNEL || 'chrome'})
const page=await browser.newPage({viewport:{width:1366,height:900}})
const errors=[],controls=[]
const button=name=>page.getByRole('button',{name,exact:true})
const progress=page.getByLabel('会诊进度')
const note='模拟病史，入院日期 2026-01-04，主诉记录待补。'
page.on('pageerror',e=>errors.push(e.message))
page.on('dialog',d=>d.accept())
await page.route('**/*',route=>{
  const req=route.request(),url=new URL(req.url())
  if (url.origin!==base.origin) return route.abort()
  if (url.pathname==='/assistant/mdt/control') controls.push(req.postDataJSON().action)
  return route.continue()
})
async function pause() {
  await button('开始会诊').click()
  await progress.getByText('会诊已启动',{exact:true}).first().waitFor({state:'attached'})
  await button('暂停会诊').click()
  await button('继续会诊').waitFor()
  assert.equal(controls.at(-1),'pause')
  assert.ok(await progress.isVisible())
}
try {
  await page.goto(new URL('/#assistant',base).href)
  await page.getByText('本地服务在线',{exact:true}).waitFor({state:'attached'})
  await button('MDT 会诊').click()
  await page.getByLabel('临床科资料').fill(note)
  await page.getByText('临床科 · 报告质控',{exact:true}).waitFor()
  await button('手动指定').click()
  await page.getByRole('checkbox',{name:'临床科'}).uncheck()
  assert.ok(await button('开始会诊').isDisabled())
  await button('自动分派').click()
  await pause()
  await button('会诊中 · 停止').click()
  await button('核对资料并重试会诊').click()
  assert.equal(await page.locator('.case-result').count(),0)
  assert.equal(await page.getByLabel('临床科资料').inputValue(),note)
  await pause()
  const count=await progress.locator('li').count()
  await page.waitForTimeout(1600)
  assert.equal(await progress.locator('li').count(),count)
  await page.setViewportSize({width:390,height:844})
  assert.ok(await progress.evaluate(el=>el.scrollWidth<=el.clientWidth+1))
  await button('继续会诊').click()
  const result=page.locator('.case-result')
  await result.waitFor({timeout:150000})
  assert.match(await result.innerText(),/2 个角色 · 1 轮 · 1 次意见投递/)
  assert.deepEqual(controls,['pause','cancel','pause','resume'])
  assert.doesNotMatch(await result.innerText(),/未提供放射|未提供超声|未提供病理/)
  await result.locator('.case-agenda > details > summary').click()
  if (process.env.SAVE_MDT_DEMO==='1') {
    mkdirSync('../local/mdt-demo',{recursive:true})
    await page.locator('.assistant-list').evaluate(el=>{el.style.height='auto'})
    await result.screenshot({path:'../local/mdt-demo/single.png'})
  }
  assert.deepEqual(errors,[])
  console.log('Scoped assignment, pause, stop, retry, resume, mobile and single-role QC OK')
} finally {await browser.close()}
