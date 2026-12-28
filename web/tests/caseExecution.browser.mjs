// Real local tool choices; use only synthetic notes in a fresh browser context.
import assert from 'node:assert/strict'
import {chromium} from 'playwright-core'

const base=new URL(process.env.WORKBENCH_URL || 'http://127.0.0.1:8024')
assert.ok(['localhost','127.0.0.1'].includes(base.hostname))
const browser=await chromium.launch({channel:process.env.BROWSER_CHANNEL || 'chrome'})
const page=await browser.newPage({viewport:{width:1260,height:850}})
const errors=[],results=[]
const label=name=>page.getByLabel(name,{exact:true})
const click=name=>page.getByRole('button',{name,exact:true}).click()
page.on('pageerror',e=>errors.push(e.message))
page.on('dialog',d=>d.accept())
await page.route('**/*',async route=>{
  const url=new URL(route.request().url())
  if (url.origin!==base.origin) return route.abort()
  if (url.pathname!=='/assistant/mdt') return route.continue()
  const response=await route.fetch({timeout:180000})
  results.push(JSON.parse((await response.text()).trim().split('\n').at(-1)).result)
  return route.fulfill({response})
})
const task='只核对最近 2 条日期和 TSH。'
async function run(index) {
  await label('会诊问题').fill(task)
  await click('开始会诊')
  const report=page.locator('.case-result').nth(index)
  await report.waitFor({timeout:190000})
  const {performance:stats,plan,assessment}=results[index]
  console.log({index,ms:stats.elapsed_ms,calls:stats.choice_calls,hits:stats.choice_hits,
    steps:plan.actions.map(a=>[a.key,a.via,a.batch,a.ms])})
  assert.equal(stats.batches,1)
  assert.equal(plan.actions.find(a=>a.key==='labs').reused,true)
  assert.deepEqual(plan.parameters,{labs:{tests:'TSH'},timeline:{order:'降序',limit:2}})
  assert.doesNotMatch(JSON.stringify(assessment.answer),/CRP/)
  await report.locator('.case-agenda > details > summary').click()
  await report.locator('.case-performance summary').click()
  assert.match(await report.locator('.case-agenda').innerText(),/并行批次 1/)
  assert.match(await report.locator('.case-performance').innerText(),/模型选择实际调用/)
  return stats
}
try {
  await page.goto(new URL('/#assistant',base).href)
  await page.getByText('本地服务在线',{exact:true}).waitFor({state:'attached'})
  await click('MDT 会诊')
  await label('临床科资料').fill('模拟检验记录，检验日期 2026-01-02，TSH 2.5 mIU/L，CRP 3 mg/L。')
  const first=await run(0)
  await click('补充会诊')
  const again=await run(1)
  assert.ok(again.choice_hits>0 && first.choice_calls>again.choice_calls)
  assert.equal(results[0].case.number,results[1].case.number)
  assert.notEqual(results[0].room,results[1].room)
  await click('补充会诊')
  await label('临床科资料').fill('模拟检验记录，检验日期 2026-01-03，TSH 3.5 mIU/L，CRP 4 mg/L。')
  const edited=await run(2)
  assert.ok(edited.choice_calls>again.choice_calls)
  assert.match(JSON.stringify(results[2].assessment.answer),/3\.5 mIU\/L/)
  assert.doesNotMatch(JSON.stringify(results[2].assessment.answer),/2\.5 mIU\/L/)
  await label('助手任务').fill('本次会诊耗时多久，哪些工具并行执行？')
  await click('追问')
  await page.locator('.case-reply').waitFor()
  assert.match(await page.locator('.case-reply').innerText(),/独立补查并行 1 批/)
  await page.setViewportSize({width:390,height:844})
  assert.ok(await page.locator('.case-agenda').last().evaluate(e=>e.scrollWidth<=e.clientWidth+1))
  assert.deepEqual(errors,[])
  console.log('PASS local filters, parallel checks, reuse, invalidation and mobile details')
} finally {await browser.close()}
