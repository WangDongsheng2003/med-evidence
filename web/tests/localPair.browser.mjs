// Opt-in. Each directory must be a separate, de-identified case with one
// thyroid ultrasound and 2–16 matching TIFF fields. Never assume H&E.
import assert from 'node:assert/strict'
import {readdirSync,readFileSync} from 'node:fs'
import {join} from 'node:path'
import {chromium} from 'playwright-core'

const base=new URL(process.env.WORKBENCH_URL || 'http://127.0.0.1:8024')
assert.ok(['localhost','127.0.0.1'].includes(base.hostname))
const folders=JSON.parse(process.env.PAIRED_THYROID_FOLDERS || '[]')
assert.ok(folders.length,'请指定已经确认的脱敏配套病例目录。')
const browser=await chromium.launch({channel:process.env.BROWSER_CHANNEL || 'chrome'})
async function exercise(folder,number) {
  const names=readdirSync(folder).sort()
  const photos=names.filter(n=>/\.(png|jpe?g)$/i.test(n))
  const blocks=names.filter(n=>/\.tiff?$/i.test(n))
  assert.equal(photos.length,1)
  assert.ok(blocks.length>=2 && blocks.length<=16)
  const page=await browser.newPage({viewport:{width:1300,height:890}})
  const label=name=>page.getByLabel(name,{exact:true})
  const button=name=>page.getByRole('button',{name,exact:true})
  const calls=[],errors=[]
  await page.addInitScript(()=>{
    const send=window.fetch
    window.fetch=async (...args)=>{
      const response=await send(...args)
      if(new URL(response.url).pathname==='/assistant/mdt') {
        const copy=response.clone()
        window.readCase=(async()=>{
          const reader=copy.body.pipeThrough(new TextDecoderStream()).getReader()
          let rest=''
          try {
            while(true) {
              const {value,done}=await reader.read()
              if(done) break
              const lines=(rest+value).split('\n')
              rest=lines.pop()
              for(const line of lines) if(line.trim()){
                const event=JSON.parse(line)
                if(event.result) return event.result
              }
            }
          } finally { reader.cancel().catch(()=>{}) }
          throw Error('没有完整的会诊结果')
        })()
      }
      return response
    }
  })
  page.on('pageerror',()=>errors.push('page error'))
  await page.route('**/*',route=>{
    const req=route.request(),url=new URL(req.url())
    if (url.origin!==base.origin || url.pathname.startsWith('/assistant/chat')) {
      errors.push('unexpected request')
      return route.abort()
    }
    if(req.method()==='POST') calls.push(url.pathname)
    return route.continue()
  })
  await page.goto(new URL('/#assistant',base).href)
  await page.getByText('本地服务在线',{exact:true}).waitFor({state:'attached'})
  const start=Date.now()
  // Remove file and directory labels from the planner's input.
  await label('选择助手附件').setInputFiles([...photos,...blocks].map((name,i)=>({
    name:'input_'+i+'.'+name.split('.').at(-1),
    mimeType:i?'image/tiff':/png$/i.test(name)?'image/png':'image/jpeg',
    buffer:readFileSync(join(folder,name))
  })))
  await page.getByText(/已整理 \d+ 份病例资料/).first().waitFor({timeout:100000})
  await label('助手任务').fill('请分析甲状腺超声和病理图块，核对关联并结合指南生成综合报告')
  await button('查看计划').click()
  const role=await label('第 1 份资料科室').inputValue()
  if (role!=='ultrasound') await label('第 1 份资料科室').selectOption('ultrasound')
  const tool=label('影像分析工具')
  await page.waitForFunction(()=>document.querySelector('[aria-label="影像分析工具"]')?.value,null,{timeout:60000})
  const proposed=await tool.inputValue()
  const via=await page.locator('.quick-tool span').innerText()
  console.log(JSON.stringify({number,role,proposed,via}))
  if(proposed!=='thyroid') await tool.selectOption('thyroid')
  await page.getByRole('checkbox',{name:/确认是甲状腺/}).check()
  assert.ok(await button('确认并执行').isDisabled())
  await page.getByRole('checkbox',{name:/染色未确认/}).check()
  assert.ok(!calls.includes('/segment'))
  const pending=page.waitForResponse(r=>new URL(r.url()).pathname==='/assistant/mdt',{timeout:120000})
  await button('确认并执行').click()
  const response=await pending
  const payload=response.request().postDataJSON()
  assert.ok(!payload.histology)
  assert.deepEqual(payload.sources.map(s=>s.tool).sort(),['measure','slide'])
  await page.locator('.case-result').waitFor({timeout:230000})
  const result=await page.evaluate(()=>window.readCase)
  assert.ok(result,'会诊未返回报告')
  assert.deepEqual(result.roles.map(r=>r.role).sort(),['pathology','qc','ultrasound'])
  assert.equal(calls.filter(p=>p==='/segment').length,1)
  assert.equal(calls.filter(p=>p==='/assistant/pathology-block').length,blocks.length)
  assert.ok(result.evidence.some(r=>r.tool==='slide' && r.text.includes('染色未确认')))
  assert.ok(result.evidence.some(r=>r.tool==='measure' && r.text.includes('px')))
  assert.ok(!result.readings.some(r=>r.tool==='histology'))
  const evidence=new Map(result.evidence.map(r=>[r.id,r.text]))
  const follow=[]
  for (const question of ['测量结果是多少？','超声和病理能相互印证吗？','参考了哪些指南？','为什么没有做染色视野检索？']) {
    const old=await page.locator('.case-reply').count()
    const response=page.waitForResponse(r=>new URL(r.url()).pathname==='/assistant/mdt/follow',{timeout:60000})
    await label('助手任务').fill(question)
    await button('追问').click()
    const reply=await (await response).json()
    await page.locator('.case-reply').nth(old).waitFor()
    assert.ok(reply.evidence.every(e=>evidence.get(e.id)===e.text))
    if (question.includes('染色')) assert.ok(reply.lines.some(r=>r.text.includes('染色未确认') && r.refs.length))
    if (question.includes('指南')) assert.ok(reply.papers.length)
    follow.push(reply.focus)
  }
  assert.deepEqual(errors,[])
  const {plan,assessment}=result
  assert.deepEqual(follow,['size','fusion','papers','strategy'])
  assert.ok(assessment.limits.some(x=>x.text.includes('染色未确认')))
  for (const key of ['slide_trace','units']) {
    const action=plan.actions.find(a=>a.key===key)
    assert.ok(action?.after && action.refs.length && action.refs.every(id=>evidence.has(id)))
  }
  assert.ok(!plan.actions.some(a=>a.key==='sample_trace'))
  assert.equal(plan.receipts.length,1)
  const [reply]=plan.receipts
  assert.equal(reply.target,'pathology')
  assert.equal(reply.tool,'slide_trace')
  assert.equal(reply.status,'returned')
  assert.ok(reply.refs.length && reply.refs.every(id=>evidence.get(id)?.startsWith('染色未确认')))
  await page.locator('.case-receipts > details > summary').click()
  assert.match(await page.locator('.case-receipts').innerText(),/核实图块检查范围/)
  assert.deepEqual(assessment.audit.failures,[])
  assert.ok(assessment.fusion.every(f=>f.status==='unlinked'))
  assert.ok(result.literature.items.length)
  assert.ok(result.literature.items.every(r=>r.title.includes('甲状腺') || /thyroid|TI[-_ ]?RADS/i.test(r.title)))
  console.log(JSON.stringify({number,blocks:blocks.length,role,proposed,via,follow,
    tools:plan.actions.map(a=>[a.key,a.via,a.state]),blocked:result.blocked,
    rounds:result.roles.map(r=>r.runs.length),citations:assessment.audit.checked,retries:result.performance.reliability.retries,
    failures:assessment.audit.failures,linked:assessment.fusion.map(f=>f.status),
    literature:result.literature?.items.map(t=>t.page),elapsed:Date.now()-start}))
  assert.equal(result.blocked,false)
  await page.close()
}
try {
  for (const [i,folder] of folders.entries()) await exercise(folder,i+1)
} finally {
  await browser.close()
}
