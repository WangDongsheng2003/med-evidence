// Local integration: real specialist tools on synthetic inputs. One induced outage.
import {chromium} from 'playwright-core'
import assert from 'node:assert/strict'
import {mkdirSync} from 'node:fs'
const base=new URL(process.env.WORKBENCH_URL || 'http://127.0.0.1:8024')
assert.ok(['localhost','127.0.0.1'].includes(base.hostname))
const browser=await chromium.launch({channel:process.env.BROWSER_CHANNEL || 'chrome'})
const page=await browser.newPage({viewport:{width:1360,height:940}})
const btn=name=>page.getByRole('button',{name,exact:true})
const label=name=>page.getByLabel(name,{exact:true})
const fill=value=>label('助手任务').fill(value)
const click=name=>btn(name).click({timeout:75000})
const keep=process.env.SAVE_MDT_DEMO==='1'
if (keep) mkdirSync('../local/mdt-demo',{recursive:true})
const calls=[],errors=[]
let outage=false
page.on('pageerror',err=>errors.push(err.message))
page.on('dialog',dialog=>dialog.accept())
await page.route('**/*',route=>{
  const req=route.request()
  const url=new URL(req.url())
  if (url.origin!==base.origin) {errors.push('network');return route.abort()}
  if (req.method()==='POST') calls.push(url.pathname)
  if (url.pathname==='/segment' && outage) return route.fulfill({status:503,json:{detail:'模拟分割不可用'}})
  if (url.pathname==='/assistant/mdt/follow') {
    assert.deepEqual(Object.keys(req.postDataJSON()).sort(),['previous','question','refs','snapshot'])
  }
  return route.continue()
})
async function start() {
  await click('确认并执行')
  await page.locator('.case-track').waitFor()
  const result=page.locator('.case-result')
  await result.waitFor({timeout:210000})
  return result
}
async function ask(q) {
  const before=calls.length
  const n=await page.locator('.case-reply').count()
  await fill(q)
  await click('追问')
  const answer=page.locator('.case-reply').nth(n)
  await answer.waitFor({timeout:40000})
  assert.deepEqual(calls.slice(before),['/assistant/mdt/follow'])
  return answer.innerText()
}
try {
  await page.goto(new URL('/#assistant',base).href)
  await page.getByText('本地服务在线',{exact:true}).waitFor({state:'attached'})
  const image=Buffer.from(await page.evaluate(()=>{
    const canvas=document.createElement('canvas')
    canvas.width=canvas.height=224
    const ctx=canvas.getContext('2d')
    ctx.fillStyle='#969696'
    ctx.fillRect(0,0,224,224)
    ctx.fillStyle='#232323'
    ctx.beginPath()
    ctx.arc(112,112,54,0,Math.PI*2)
    ctx.fill()
    return canvas.toDataURL().split(',')[1]
  }),'base64')
  async function imagePlan() {
    await label('选择助手附件').setInputFiles({name:'sample.png',mimeType:'image/png',buffer:image})
    await label('移除附件').waitFor()
    await fill(outage?'帮我分析这张图片，测量目标区域，并结合相关指南生成一份报告。':'帮我分析一下这张图片')
    await btn('查看计划').click({timeout:10000})
    await label('第 1 份资料科室').selectOption('ultrasound')
    if (!outage) {
      await page.waitForFunction(()=>document.querySelector('[aria-label="影像分析工具"]')?.value,{},{timeout:42000})
      assert.ok(calls.includes('/assistant/mdt/image-plan'))
      console.log('image planner:',await label('影像分析工具').inputValue())
      await label('影像分析工具').selectOption('thyroid')
    }
    assert.ok(await btn('确认并执行').isDisabled())
    assert.match(await label('计划检索词').inputValue(),/甲状腺/)
    await page.getByRole('checkbox',{name:/确认是甲状腺/}).check()
  }
  if (!process.env.ONLY_BATCH && !process.env.ONLY_PAIRED) {
    await imagePlan()
    assert.ok(!calls.includes('/segment'))
    if (keep) await page.locator('dialog').screenshot({path:'../local/mdt-demo/agent-plan.png'})
    const result=await start()
    assert.equal(await result.locator('.case-outline img').count(),1)
    assert.match(await ask('测量结果是多少？'),/px/)
    assert.match(await ask('依据是哪条原文？'),/E1\.1/)
    assert.match(await ask('参考了哪些指南？'),/检索词/)
    assert.match(await ask('请再查一下相关指南'),/本次补查/)
    if (keep) await page.screenshot({path:'../local/mdt-demo/agent-follow.png'})
    await click('新任务')
    outage=true
    await imagePlan()
    const fallback=await start()
    assert.match(await fallback.innerText(),/暂停导出/)
    assert.ok(calls.includes('/vision/ask'))
    assert.match(await ask('为什么不能导出？'),/超声测量未完成/)
    assert.doesNotMatch(await ask('读数呢？'),/\d+ px/)
    assert.equal(await btn('导出 PDF').count(),0)
    await click('新任务')
    console.log('synthetic image, local segmentation, evidence follow-up and guarded fallback OK')
  }
  await page.setViewportSize({width:390,height:844})
  const file=(n,text)=>({name:'record-'+n+'.txt',mimeType:'text/plain',buffer:Buffer.from(text)})
  if (process.env.ONLY_PAIRED) {
    const tiles=await page.evaluate(()=>{
      const c=document.createElement('canvas')
      c.width=672
      c.height=224
      const ctx=c.getContext('2d')
      ctx.fillStyle='#e3bbd2'
      ctx.fillRect(0,0,c.width,c.height)
      ctx.fillStyle='#694573'
      for (let i=0;i<3;i++) ctx.fillRect(224*i+30,45,30+i*10,70)
      return c.toDataURL().split(',')[1]
    })
    const pic=(name,buffer)=>({name,mimeType:'image/png',buffer})
    await label('选择助手附件').setInputFiles([pic('u.png',image),pic('p.png',Buffer.from(tiles,'base64')),
      file(3,'主诉为颈部不适。'),file(4,'放射科记录。颈部 CT 检查。')])
    await page.getByText('已整理 4 份病例资料',{exact:true}).waitFor({timeout:160000})
    await fill('综合分析甲状腺超声与病理资料，测量目标，结合指南生成报告')
    await click('查看计划')
    await label('第 1 份资料科室').selectOption('ultrasound')
    await label('第 2 份资料科室').selectOption('pathology')
    await page.getByRole('checkbox',{name:/确认是甲状腺/}).check()
    await page.getByRole('checkbox',{name:/确认是 H&E/}).check({timeout:90000})
    await click('参考视野 2')
    assert.ok(!calls.includes('/segment'))
    assert.ok(await page.locator('dialog').evaluate(el=>el.scrollWidth<=el.clientWidth+1))
    const sent=page.waitForRequest(req=>new URL(req.url()).pathname==='/assistant/mdt',{timeout:100000})
    const result=await start()
    const body=(await sent).postDataJSON()
    assert.equal(body.histology.anchor,1)
    assert.deepEqual(body.sources.map(s=>s.tool).sort(),['document','document','measure','slide'])
    assert.equal(calls.filter(p=>p==='/segment').length,1)
    assert.equal(await result.locator('.case-outline img').count(),1)
    assert.equal(await result.locator('.he-matches img').count(),3)
    assert.equal(await result.locator('.case-fusion > details').count(),6)
    assert.match(await ask('超声与病理能相互印证吗？'),/标本号|完整原件/)
    assert.match(await result.innerText(),/5 个角色/)
    assert.deepEqual(errors,[])
    console.log('paired images, two records, segmentation, HE field retrieval and five roles OK')
    await click('新任务')
  }
  await label('选择助手附件').setInputFiles([
    file(1,'放射科记录。目标编号 A1，检查日期 2026-01-03。'),
    file(2,'主诉为颈部不适。取材日期 2026-01-08。标本号 S01。'),
    file(3,'超声报告。目标编号 A1。左叶结节 1.2 × 0.8 cm。'),
    file(4,'病理报告。接收日期 2026-01-09。标本号 S02。')
  ])
  await click('查看计划')
  assert.deepEqual(await page.locator('.quick-source select').evaluateAll(nodes=>nodes.map(n=>n.value)),
    ['radiology','clinical','ultrasound','pathology'])
  assert.ok(await page.locator('dialog').evaluate(el=>el.scrollWidth<=el.clientWidth+1))
  if (keep) await page.screenshot({path:'../local/mdt-demo/agent-batch.png'})
  const batch=await start()
  assert.match(await batch.innerText(),/5 个角色/)
  assert.equal(await batch.locator('.case-fusion > details').count(),6)
  assert.match(await batch.locator('.case-fusion').innerText(),/标本号待核对/)
  assert.match(await ask('哪些记录有冲突？'),/标本号/)
  assert.match(await ask('查看对应原文'),/S02/)
  assert.match(await ask('调用了哪些工具？'),/报告质控/)
  await click('补充会诊')
  assert.equal(await page.locator('.case-material').count(),4)
  assert.deepEqual(errors,[])
  console.log('four reports, automatic five-role dispatch and cross-turn evidence OK')
} catch(err) {
  console.log(calls.slice(-15),errors,(await page.locator('body').innerText()).slice(-500))
  if (keep) await page.screenshot({path:'../local/mdt-demo/agent-error.png'})
  throw err
} finally {await browser.close()}
