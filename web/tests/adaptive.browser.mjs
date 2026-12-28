// Run against the local model and workbench, with synthetic text only.
import assert from 'node:assert/strict'
import {chromium} from 'playwright-core'

const base=new URL(process.env.WORKBENCH_URL || 'http://127.0.0.1:8024')
assert.ok(['127.0.0.1','localhost'].includes(base.hostname))
const browser=await chromium.launch({channel:process.env.BROWSER_CHANNEL || 'chrome'})
const page=await browser.newPage({viewport:{width:1280,height:870}})
const errors=[],results=[]
const label=name=>page.getByLabel(name,{exact:true})
const click=name=>page.getByRole('button',{name,exact:true}).click()
page.on('pageerror',err=>errors.push(err.message))
page.on('dialog',d=>d.accept())
await page.route('**/*',async route=>{
  const url=new URL(route.request().url())
  if (url.origin!==base.origin) return route.abort()
  if (url.pathname==='/assistant/mdt') {
    const response=await route.fetch({timeout:220000})
    results.push(JSON.parse((await response.text()).trim().split('\n').at(-1)).result)
    return route.fulfill({response})
  }
  return route.continue()
})
async function review(question,notes){
  await click('MDT 会诊')
  await label('会诊问题').fill(question)
  for (const [name,text] of Object.entries(notes)) await label(name+'资料').fill(text)
  await click('开始会诊')
  await label('本次回答').waitFor({timeout:240000})
  const data=results.at(-1)
  console.log(data.plan.actions.map(s=>[s.key,s.via,s.state]),data.assessment.answer)
  assert.ok(!data.blocked)
  assert.ok(data.assessment.answer.lines.every(line=>line.refs.every(id=>data.evidence.some(e=>e.id===id))))
  if (process.env.SAVE_MDT_DEMO==='1') {
    await label('本次回答').screenshot({path:'../local/adaptive-answer-'+results.length+'.png'})
  }
  return data
}
try {
  await page.goto(new URL('/#assistant',base).href)
  await page.getByText('本地服务在线',{exact:true}).waitFor({state:'attached'})
  const first=await review('请核对标本号，计算取材到接收相隔几天。',{
    临床科:'模拟取材记录，标本号 S01，取材日期 2026-03-01。',
    病理科:'模拟病理登记，标本号 S01，接收日期 2026-03-04。'
  })
  assert.deepEqual(first.plan.initial.sort(),['linkage','timeline'])
  assert.equal(first.plan.actions.at(-1).key,'interval')
  assert.match(await label('本次回答').innerText(),/相隔 3 天/)
  await label('本次回答').locator('summary').first().click()
  assert.match(await label('本次回答').innerText(),/S01/)
  await label('助手任务').fill('为什么选择这些工具？')
  await click('追问')
  await page.locator('.case-reply').waitFor()
  assert.match(await page.locator('.case-reply').innerText(),/追加计算取材至接收间隔/)
  await click('新任务')
  const second=await review('只核对报告尺寸和单位，不要整理时间线。',{
    放射科:'模拟影像所见，检查日期 2026-03-04，原文范围约为 12 × 7 mm，请复核。'
  })
  assert.deepEqual(second.plan.actions.map(s=>s.key),['measurements','raw_sizes','units'])
  assert.match(await label('本次回答').innerText(),/12 × 7 mm/)
  await page.locator('.case-agenda > details > summary').click()
  assert.match(await page.locator('.case-agenda').innerText(),/重新规划/)
  await page.setViewportSize({width:390,height:844})
  assert.ok(await label('本次回答').evaluate(el=>el.scrollWidth<=el.clientWidth+1))
  await page.setViewportSize({width:1280,height:870})
  await click('新任务')
  await label('选择助手附件').setInputFiles({
    name:'sample.txt',mimeType:'text/plain',
    buffer:Buffer.from('模拟检验报告。检验日期 2026-03-01，TSH 2.5 mIU/L，CRP 3 mg/L。')
  })
  await label('助手任务').fill('只核对 TSH 检验结果及单位。')
  await click('查看计划')
  assert.equal(await label('第 1 份资料科室').inputValue(),'clinical')
  await click('确认并执行')
  await label('本次回答').waitFor({timeout:240000})
  assert.deepEqual(results.at(-1).plan.actions.map(s=>s.key),['labs'])
  assert.match(await label('本次回答').innerText(),/TSH.*2\.5 mIU\/L/)
  assert.doesNotMatch(await label('本次回答').innerText(),/CRP/)
  assert.deepEqual(errors,[])
  console.log('Live case tool selection, conditional checks, recovery and replies OK')
} finally {await browser.close()}
