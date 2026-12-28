// Live local model and local mask service. Only synthetic notes and geometric images.
import assert from 'node:assert/strict'
import {mkdirSync,readFileSync} from 'node:fs'
import {chromium} from 'playwright-core'

const base=new URL(process.env.WORKBENCH_URL || 'http://127.0.0.1:8024')
assert.ok(['127.0.0.1','localhost'].includes(base.hostname))
const browser=await chromium.launch({channel:process.env.BROWSER_CHANNEL || 'chrome'})
const p=await browser.newPage({viewport:{width:1440,height:950}})
const errors=[],api=[]
const byLabel=name=>p.getByLabel(name,{exact:true})
const click=name=>p.getByRole('button',{name,exact:true}).click()
const keep=process.env.SAVE_MDT_DEMO==='1'
if (keep) mkdirSync('../local/mdt-demo',{recursive:true})
p.on('dialog',dialog=>dialog.accept())
p.on('pageerror',e=>errors.push(e.message))
await p.route('**/*',route=>{
  const req=route.request(),url=new URL(req.url())
  if (url.origin!==base.origin) return route.abort()
  if (req.method()==='POST') {
    api.push(url.pathname)
    if (url.pathname==='/assistant/mdt') {
      const body=req.postDataJSON()
      if (/data:image|\.png|[A-Za-z0-9+/]{500}/.test(req.postData())) errors.push('unexpected raw file')
      if (api.includes('/segment')) {
        const types=body.sources.map(s=>s.role+'/'+s.tool)
        for (const tag of ['pathology/vision','pathology/slide','ultrasound/measure'])
          if (!types.includes(tag)) errors.push('missing '+tag)
      }
    }
  }
  return route.continue()
})
async function addPicture(role,colour) {
  const buffer=Buffer.from(await p.evaluate(colour=>{
    const canvas=document.createElement('canvas')
    canvas.width=canvas.height=224
    const ctx=canvas.getContext('2d')
    ctx.fillStyle=colour?'#edd3df':'#969696'
    ctx.fillRect(0,0,224,224)
    ctx.fillStyle=colour?'#7a4590':'#232323'
    ctx.beginPath()
    ctx.arc(112,112,54,0,Math.PI*2)
    ctx.fill()
    return canvas.toDataURL().split(',')[1]
  },colour),'base64')
  await byLabel(role+'图片').setInputFiles({name:'sample.png',mimeType:'image/png',buffer})
}
async function run(n){
  await click('开始会诊')
  if (n===0 && keep) {
    const current=p.getByLabel('会诊进度')
    await current.locator('.case-job').first().waitFor({timeout:55000})
    await current.screenshot({path:'../local/mdt-demo/progress.png'})
  }
  const result=p.locator('.case-result').nth(n)
  await result.or(p.getByRole('alert')).first().waitFor({timeout:210000})
  assert.ok(await result.isVisible(),await p.getByRole('alert').allTextContents().then(x=>x.join()))
  assert.match(await result.innerText(),/20 次意见投递/)
  if(keep) {
    await p.locator('.assistant-list').evaluate(el=>{el.style.height='auto'})
    await result.screenshot({path:'../local/mdt-demo/review-'+n+'.png'})
  }
  return result
}
try {
  await p.goto(new URL('/#assistant',base).href)
  await p.getByText('本地服务在线',{exact:true}).waitFor({state:'attached'})
  await click('MDT 会诊')
  await click('填入模拟病例')
  assert.equal(await p.getByText('填入模拟病例').count(),0)
  const first=await run(0)
  assert.match(await first.innerText(),/5 个角色 · 3 轮 · 20 次意见投递 · 2 次定向核查/)
  const directed=first.locator('.case-requests details')
  assert.equal(await directed.count(),2)
  await directed.first().locator('summary').click()
  assert.match(await directed.first().innerText(),/回执.*仍有分歧/)
  assert.match(await directed.first().innerText(),/S01|S02/)
  const agenda=first.locator('.case-agenda')
  assert.match(await agenda.innerText(),/本机模型.*回查 2 科/)
  await agenda.locator('summary').click()
  assert.match(await agenda.innerText(),/临床科.*标本号待核对/)
  assert.match(await agenda.innerText(),/病理科.*标本号待核对/)
  if (keep) await first.screenshot({path:'../local/mdt-demo/plan.png'})
  assert.match(await first.innerText(),/标本号待核对/)
  assert.match(await first.innerText(),/S01/)
  assert.match(await first.innerText(),/S02/)
  assert.match(await first.locator('.case-index').innerText(),/二次会诊/)
  const serial=(await first.locator('.case-index > b').innerText()).split(' · ')[0]
  assert.equal(await first.getByRole('button',{name:'导出 PDF'}).count(),0)
  assert.ok(await first.getByRole('button',{name:'导出会诊草稿'}).isDisabled())
  await click('补充资料重新会诊')
  assert.equal(await p.locator('.case-field .case-followup').count(),2)
  await p.getByText(/上次待核.*病理登记/).waitFor()
  const path=byLabel('病理科资料')
  await path.fill((await path.inputValue()).replace('S02','S01'))
  await addPicture('超声科',false)
  await addPicture('病理科',true)
  await p.getByRole('checkbox',{name:/确认是甲状腺超声/}).check()
  await p.setViewportSize({width:390,height:844})
  assert.ok(await p.evaluate(()=>document.querySelector('dialog').scrollWidth<=document.querySelector('dialog').clientWidth))
  await p.setViewportSize({width:1440,height:950})
  const second=await run(1)
  await second.locator('.case-report-fold > summary').click()
  assert.equal(await second.locator('.case-index > b').innerText(),serial+' · 第 2 版')
  assert.match(await second.locator('.case-index').innerText(),/本轮记录一致/)
  const pdf=second.getByRole('button',{name:'导出 PDF'})
  assert.ok(await pdf.isDisabled())
  assert.equal(await second.locator('.case-outline img').count(),1)
  assert.match(await second.innerText(),/标本时间顺序/)
  assert.match(await second.innerText(),/仅记录像素/)
  await second.getByRole('checkbox').check()
  const download=p.waitForEvent('download')
  await second.getByRole('button',{name:'导出会诊草稿'}).click()
  const txt=readFileSync(await (await download).path(),'utf8')
  assert.match(txt,/任务规划/)
  assert.match(txt,/协同过程/)
  assert.doesNotMatch(txt,/仍有分歧/)
  assert.match(txt,/综合报告/)
  assert.match(await second.locator('.case-assessment').innerText(),/12 × 8 mm|近白像素|像素/)
  for (const marker of ['病史与主诉','标本号记录相同','标本时间顺序','12 × 8 mm','近白像素','像素','交叉复核'])
    assert.ok(txt.includes(marker),marker)
  assert.doesNotMatch(txt,/S02|sample\.png|data:image/)
  assert.deepEqual(api,['/assistant/mdt','/segment','/vision/ask','/assistant/mdt'])
  await second.getByLabel('PDF 影像范围').selectOption('include')
  const doc=p.waitForEvent('download')
  await pdf.click()
  const file=await doc
  assert.equal(readFileSync(await file.path()).subarray(0,5).toString(),'%PDF-')
  if (keep) await file.saveAs('../local/mdt-demo/verified-case.pdf')
  assert.equal(api.at(-1),'/assistant/mdt/pdf')
  assert.deepEqual(errors,[])
  await click('补充资料重新会诊')
  assert.equal(await p.locator('.case-field .case-followup').count(),0)
  assert.ok(!await p.getByRole('checkbox',{name:/确认是甲状腺超声/}).isChecked())
  await p.keyboard.press('Escape')
  await click('新任务')
  await click('MDT 会诊')
  assert.equal(await p.locator('.case-photo img').count(),0)
  console.log('Live role handoff, mismatch, US mask, slide review and corrected export OK',api)
} catch(err) {
  console.log((await p.locator('body').innerText()).slice(-750),errors,api)
  throw err
} finally {await browser.close()}
