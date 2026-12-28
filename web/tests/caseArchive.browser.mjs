// Run on a local workbench with a thyroid reference collection, using synthetic notes.
import assert from 'node:assert/strict'
import {chromium} from 'playwright-core'
import {mkdirSync,readFileSync} from 'node:fs'

const base=new URL(process.env.WORKBENCH_URL || 'http://127.0.0.1:8024')
assert.ok(['127.0.0.1','localhost'].includes(base.hostname))
const browser=await chromium.launch({channel:process.env.BROWSER_CHANNEL || 'chrome'})
const p=await browser.newPage({viewport:{width:1360,height:900}})
const button=(name,root=p)=>root.getByRole('button',{name,exact:true})
const label=name=>p.getByLabel(name,{exact:true})
const errors=[],requests=[]
const keep=process.env.SAVE_MDT_DEMO==='1'
if (keep) mkdirSync('../local/mdt-demo',{recursive:true})
p.on('dialog',dialog=>dialog.accept())
p.on('pageerror',e=>errors.push(e.message))
await p.route('**/*',route=>{
  const url=new URL(route.request().url())
  if (url.origin!==base.origin) return route.abort()
  requests.push(url.pathname)
  return route.continue()
})
async function run(index=0) {
  await button('开始会诊').click()
  const result=p.locator('.case-result').nth(index)
  await result.waitFor({timeout:200000})
  return result
}
async function save(result,n) {
  await button('保存病例',result).click()
  await button('保存到本机').click()
  await result.getByText('已保存至任务历史 · V'+n,{exact:true}).waitFor()
}
async function history(n) {
  await button('任务历史').click()
  await p.locator('.task-list summary').first().click()
  assert.equal(await p.locator('.task-version').count(),n)
  await button('查看记录').first().click()
}
try {
  await p.goto(new URL('/#assistant',base).href)
  await p.getByText('本地服务在线',{exact:true}).waitFor({state:'attached'})
  await button('MDT 会诊').click()
  await button('填入模拟病例').click()
  await p.getByText('查阅本地文献（可选）',{exact:true}).click()
  await label('文献检索词').fill('甲状腺结节 超声测量')
  const first=await run()
  assert.equal(requests.includes('/assistant/mdt/archive'),false)
  assert.equal(await button('导出 PDF').count(),0)
  await first.locator('.case-memory summary').click()
  assert.ok(await button('核对原文').count()>0)
  const opened=p.waitForResponse(r=>r.url().includes('/evidence/'))
  await button('核对原文').first().click()
  assert.ok((await opened).ok())
  await button('关闭',p.locator('dialog')).click()
  const serial=(await first.locator('.case-index > b').innerText()).split(' · ')[0]
  await save(first,1)
  await p.reload()
  await p.getByText('本地服务在线',{exact:true}).waitFor({state:'attached'})
  await history(1)
  await button('恢复会诊').click()
  await p.getByText(/已恢复病例文字/).waitFor()
  assert.equal(await button('导出 PDF').count(),0)
  await button('补充资料重新会诊').click()
  const path=label('病理科资料')
  assert.match(await path.inputValue(),/S02/)
  assert.equal(await label('文献检索词').inputValue(),'甲状腺结节 超声测量')
  await path.fill((await path.inputValue()).replace('S02','S01'))
  const second=await run(1)
  assert.equal(await second.locator('.case-index > b').innerText(),serial+' · 第 2 版')
  await save(second,2)
  await history(2)
  await label('对比版本').selectOption('1')
  await p.getByText(/V1 → V2/).waitFor()
  assert.match(await p.locator('.case-compare').innerText(),/暂停导出/)
  assert.match(await p.locator('.case-compare').innerText(),/S01/)
  assert.match(await p.locator('.case-compare').innerText(),/S02/)
  if (keep) await p.locator('dialog').screenshot({path:'../local/mdt-demo/compare.png'})
  await button('恢复会诊').click()
  await p.locator('.case-result').nth(1).waitFor({state:'detached'})
  assert.equal(await p.locator('.case-index > b').innerText(),serial+' · 第 2 版')
  assert.ok(await button('导出 PDF').isDisabled())
  await p.locator('.case-result').getByRole('checkbox').check()
  const file=p.waitForEvent('download')
  await button('导出 PDF').click()
  const download=await file
  assert.equal(readFileSync(await download.path()).subarray(0,4).toString(),'%PDF')
  if (keep) await download.saveAs('../local/mdt-demo/archived-case.pdf')
  await button('新任务').click()
  await button('MDT 会诊').click()
  await button('填入模拟病例').click()
  const other=await run()
  const before=requests.length
  await button('查找相似记录',other).click()
  await other.getByText(/相同标签/).waitFor()
  assert.match(await other.locator('.case-memory').innerText(),/甲状腺/)
  assert.equal(requests.length,before)
  await button('任务历史').click()
  await label('筛选任务').fill('甲状腺')
  await p.locator('.task-list summary').click()
  await button('删除任务').click()
  await p.getByText(/暂无保存的任务/).first().waitFor()
  assert.deepEqual(errors,[])
  console.log('PASS: references / blocked restore / revision / diff / restored PDF / local matching / deletion')
} catch(err) {
  console.error(errors,requests.slice(-6),await p.locator('[role=alert]').allTextContents())
  if (keep) await p.screenshot({path:'../local/mdt-demo/issue.png'})
  throw err
} finally {await browser.close()}
