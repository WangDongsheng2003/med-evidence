// Opt-in local workflow with fictional reports. No cloud calls or patient files.
import {chromium} from 'playwright-core'
import assert from 'node:assert/strict'
import {readFileSync} from 'node:fs'

const base=new URL(process.env.WORKBENCH_URL || 'http://127.0.0.1:8024')
assert.ok(['localhost','127.0.0.1'].includes(base.hostname))
const browser=await chromium.launch({channel:process.env.BROWSER_CHANNEL || 'chrome'})
const page=await browser.newPage({viewport:{width:1366,height:900}})
const label=name=>page.getByLabel(name,{exact:true})
const button=name=>page.getByRole('button',{name,exact:true})
const errors=[]
page.on('pageerror',e=>errors.push(e.name))
await page.route('**/*',r=>{
  const url=new URL(r.request().url())
  if(url.origin!==base.origin || url.pathname.startsWith('/assistant/chat')){
    errors.push('unexpected request')
    return r.abort()
  }
  return r.continue()
})
try {
  await page.goto(new URL('/#assistant',base).href)
  await page.getByText('本地服务在线',{exact:true}).waitFor({state:'attached'})
  await label('选择助手附件').setInputFiles([3,1,2].map(i=>({
    name:'doc'+i+'.txt',mimeType:'text/plain',buffer:readFileSync(new URL('../../examples/visits/0'+i+'.txt',import.meta.url))
  })))
  await page.getByText(/已整理 3 份病例资料/).first().waitFor({timeout:120000})
  await label('助手任务').fill('模拟资料演示，按目标对照三次超声检查的尺寸变化。')
  await button('查看计划').click()
  for(let i=1;i<=3;i++) await label('第 '+i+' 份资料科室').selectOption('ultrasound')
  if(await label('计划检索词').count()) await label('计划检索词').fill('')
  await button('确认并执行').click()
  const result=page.locator('.case-result')
  await result.waitFor({timeout:225000})
  assert.match(await result.locator('.case-verdict').innerText(),/待人工复核/)
  const panel=result.locator('.target-records')
  await panel.locator('summary').first().click()
  const entries=panel.locator('.target-entry')
  assert.equal(await entries.count(),6)
  assert.match(await entries.first().innerText(),/2026-01-02.*A1/)
  await entries.nth(2).locator('summary').first().click()
  assert.match(await entries.nth(2).innerText(),/长 1.4 cm/)
  if(process.env.SAVE_P2==='1') {
    await panel.scrollIntoViewIfNeeded()
    await page.screenshot({path:'../local/field-checks/p2-targets.png'})
  }
  await page.setViewportSize({width:390,height:844})
  await panel.scrollIntoViewIfNeeded()
  if(process.env.SAVE_P2==='1') {
    await page.screenshot({path:'../local/field-checks/p2-phone.png'})
    console.log(await panel.evaluate(node=>[node.clientWidth,node.scrollWidth]))
  }
  assert.ok(await panel.evaluate(node=>node.scrollWidth<=node.clientWidth+1))
  assert.ok(await button('导出 PDF').isDisabled())
  await page.getByRole('checkbox',{name:/我已核对资料来源/}).check()
  const pending=page.waitForEvent('download')
  await button('导出 PDF').click()
  const pdf=await pending
  assert.equal(await pdf.failure(),null)
  if(process.env.SAVE_P2==='1') await pdf.saveAs('../local/field-checks/p2-browser.pdf')
  await label('助手任务').fill('查看目标号 A1 的历次尺寸')
  const follow=page.waitForResponse(r=>new URL(r.url()).pathname==='/assistant/mdt/follow')
  await label('助手任务').press('Enter')
  const reply=await (await follow).json()
  assert.equal(reply.focus,'size')
  assert.equal(reply.lines.length,5)
  assert.ok(!reply.lines.some(r=>r.text.includes('B2')))
  assert.deepEqual(errors,[])
  console.log(JSON.stringify({targets:2,visits:3,observations:6,recalled:reply.lines.length,pdf:true}))
} finally {
  await browser.close()
}
