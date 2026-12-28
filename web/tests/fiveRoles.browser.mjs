// Opt-in, one de-identified case with four departmental text files in a declared order.
import assert from 'node:assert/strict'
import {readFileSync} from 'node:fs'
import {chromium} from 'playwright-core'

const base=new URL(process.env.WORKBENCH_URL || 'http://127.0.0.1:8024')
assert.ok(['localhost','127.0.0.1'].includes(base.hostname))
const paths=JSON.parse(process.env.CASE_TEXT_FILES || '[]')
const roles=['clinical','radiology','ultrasound','pathology']
assert.equal(paths.length,roles.length)
const browser=await chromium.launch({channel:process.env.BROWSER_CHANNEL || 'chrome'})
const page=await browser.newPage()
const label=name=>page.getByLabel(name,{exact:true})
const click=name=>page.getByRole('button',{name,exact:true}).click()
const errors=[]
let result
try {
  page.on('pageerror',()=>errors.push('page error'))
  await page.route('**/*',async route=>{
    const url=new URL(route.request().url())
    if(url.origin!==base.origin || url.pathname.startsWith('/assistant/chat')) {
      errors.push('unexpected request')
      return route.abort()
    }
    if(url.pathname==='/assistant/mdt'){
      const response=await route.fetch({timeout:240000})
      result=JSON.parse((await response.text()).trim().split('\n').at(-1)).result
      return route.fulfill({response})
    }
    return route.continue()
  })
  await page.goto(new URL('/#assistant',base).href)
  await page.getByText('本地服务在线',{exact:true}).waitFor({state:'attached'})
  await label('选择助手附件').setInputFiles(paths.map((p,i)=>({
    name:'doc'+i+'.txt',mimeType:'text/plain',buffer:readFileSync(p)
  })))
  await page.getByText(/已整理 4 份病例资料/).first().waitFor({timeout:130000})
  await label('助手任务').fill('同一公开病例的文字摘要。请分别核对影像尺寸、取材与目标归属，汇总证据和缺项。')
  await click('查看计划')
  const selected=[]
  for (const [i,role] of roles.entries()) {
    const field=label('第 '+(i+1)+' 份资料科室')
    selected.push((await field.inputValue())===role)
    if(!selected[i]) await field.selectOption(role)
  }
  console.log(JSON.stringify({selected}))
  await click('确认并执行')
  await page.locator('.case-result').waitFor({timeout:260000})
  const {plan,assessment}=result
  const ids=new Set(result.evidence.map(e=>e.id))
  console.log(JSON.stringify({participants:result.roles.map(r=>[r.role,r.status,r.runs.length]),blocked:result.blocked,
    receipts:plan.receipts.map(r=>[r.target,r.tool,r.status,r.refs]),
    deliveries:result.deliveries.length,retries:result.performance.reliability.retries,
    model_ms:result.performance.reliability.model_ms,disabled:result.performance.reliability.disabled,
    checks:assessment.audit, outcome:plan.outcome,initial:plan.initial,steps:plan.actions.map(s=>[s.key,s.via,s.state,s.after,s.refs]),
    pairs:assessment.fusion.map(p=>p.status),calls:result.performance.reliability.calls,
    exchanges:plan.handoffs.length,reads:result.performance.reliability.reads,ms:result.performance.elapsed_ms}))
  assert.deepEqual(result.roles.map(r=>r.role).sort(),[...roles,'qc'].sort())
  assert.ok(result.roles.every(r=>r.runs.length>=2 && (r.role==='qc'||r.refs.length)))
  assert.ok(plan.automatic)
  assert.equal(assessment.fusion.length,6)
  assert.ok(assessment.fusion.every(p=>['unlinked','review'].includes(p.status)))
  assert.deepEqual(assessment.audit.failures,[])
  assert.equal(result.blocked,false)
  assert.ok(result.deliveries.length>=20)
  assert.ok(plan.actions.some(s=>s.key==='sample_trace' && s.refs.length))
  assert.ok(plan.actions.some(s=>s.key==='site_trace' && s.refs.length))
  assert.ok(plan.actions.some(s=>s.key==='size_context' && s.after && s.refs.length))
  const owners=new Map(result.case.manifest.map(m=>[m.id,m.role]))
  assert.equal(plan.receipts.length,6)
  assert.equal(new Set(plan.receipts.map(r=>r.target+'-'+r.tool)).size,6)
  for(const receipt of plan.receipts) {
    assert.equal(receipt.sender,'qc')
    assert.equal(receipt.status,'returned')
    assert.ok(receipt.refs.length && receipt.refs.every(id=>ids.has(id) && owners.get(id.split('.')[0])===receipt.target))
  }
  assert.ok(plan.actions.some(s=>s.after && s.refs.length))
  assert.ok(plan.actions.every(s=>(s.refs||[]).every(id=>ids.has(id))))
  const panel=page.locator('.case-receipts')
  await panel.locator('> details > summary').click()
  assert.match(await panel.innerText(),/4 科 · 6 项回执/)
  await panel.locator('details details > summary').first().click()
  await page.locator('.case-agenda > details > summary').click()
  await page.locator('.case-agenda details details').filter({hasText:'查看补查依据'}).first().locator('summary').first().click()
  const focus=[]
  for(const q of ['自动追加了哪些工具？','超声和病理能相互印证吗？','还需要补充什么资料？','报告尺寸是多少？','查看科室回执']) {
    const count=await page.locator('.case-reply').count()
    const pending=page.waitForResponse(r=>new URL(r.url()).pathname==='/assistant/mdt/follow')
    await label('助手任务').fill(q)
    await click('追问')
    const answer=await (await pending).json()
    await page.locator('.case-reply').nth(count).waitFor()
    assert.ok(answer.refs.every(r=>ids.has(r)))
    if(!count) assert.ok(answer.lines.some(r=>r.text.includes('据此追加') && r.refs.length))
    if(q==='查看科室回执') assert.deepEqual(new Set(answer.refs),ids)
    focus.push(answer.focus)
  }
  console.log(JSON.stringify({focus}))
  assert.deepEqual(focus,['strategy','fusion','needed','size','actions'])
  assert.deepEqual(errors,[])
} finally {
  await browser.close()
}
