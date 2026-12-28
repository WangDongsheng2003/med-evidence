// Real local analysis on invented records and a geometric input. No clinical data.
import assert from 'node:assert/strict'
import {chromium} from 'playwright-core'

const base=new URL(process.env.WORKBENCH_URL || 'http://127.0.0.1:8024')
assert.ok(['localhost','127.0.0.1'].includes(base.hostname))
const browser=await chromium.launch({channel:process.env.BROWSER_CHANNEL || 'chrome'})
const page=await browser.newPage({viewport:{width:390,height:844}})
const button=name=>page.getByRole('button',{name,exact:true})
const label=name=>page.getByLabel(name,{exact:true})
const errors=[], calls=[]
page.on('pageerror',err=>errors.push(err.message))
page.on('dialog',dialog=>dialog.accept())
await page.route('**/*',route=>{
  const req=route.request(),url=new URL(req.url())
  if(url.origin!==base.origin) return route.abort()
  if(req.method()==='POST') calls.push(url.pathname)
  return route.continue()
})
async function result(i){
  const section=page.locator('.case-result').nth(i)
  await section.waitFor({timeout:150000})
  return section
}
try {
  await page.goto(new URL('/#assistant',base).href)
  await page.getByText('本地服务在线',{exact:true}).waitFor({state:'attached'})
  await button('MDT 会诊').click()
  await label('会诊问题').fill('计算取材到接收相隔几天')
  await page.getByText('批量添加病例资料',{exact:true}).click()
  const doc=(i,text)=>({name:'sample'+i+'.txt',mimeType:'text/plain',buffer:Buffer.from(text)})
  await label('批量选择病例资料').setInputFiles([
    doc(1,'临床记录。标本号 S01。计划取材日期 2026-01-01，实际未取材。'),
    doc(2,'病理报告。标本号 S01。接收日期 2026-01-03。')
  ])
  await label('资料 2 归属').waitFor()
  assert.equal(await label('资料 1 归属').inputValue(),'clinical')
  assert.equal(await label('资料 2 归属').inputValue(),'pathology')
  await button('开始会诊').click()
  const blocked=await result(0)
  assert.match(await blocked.innerText(),/暂停导出/)
  assert.match(await blocked.innerText(),/实际完成了吗/)
  assert.doesNotMatch(await blocked.innerText(),/相隔 2 天/)
  assert.equal(calls.filter(p=>p==='/reports/import').length,2)
  await button('新任务').click()
  await button('MDT 会诊').click()
  await label('会诊问题').fill('核对超声测量尺寸和目标号')
  await label('超声科资料').fill('甲状腺超声报告。目标号 A1，左叶结节 1.2 × 0.8 cm。')
  const buffer=Buffer.from(await page.evaluate(()=>{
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
  await label('超声科图片').setInputFiles({name:'sample.png',mimeType:'image/png',buffer})
  await page.getByRole('checkbox',{name:/确认是甲状腺超声/}).check()
  await button('开始会诊').click()
  const first=await result(0)
  await first.locator('.case-report-fold > summary').click()
  assert.match(await first.innerText(),/仍有影像未绑定/)
  await button('追加原文 / 核对目标').click()
  await page.getByLabel(/对应目标/).first().selectOption('A1')
  assert.ok(await button('确认复核').isDisabled())
  await page.getByRole('checkbox',{name:/已对照原图/}).check()
  const before=calls.length
  await button('确认复核').click()
  const second=await result(1)
  await second.locator('.case-report-fold > summary').click()
  assert.match(await second.innerText(),/人工核对归属.*A1/)
  assert.deepEqual(calls.slice(before),['/assistant/mdt/supplement'])
  assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=window.innerWidth+1))
  assert.deepEqual(errors,[])
  console.log('Upload, routing, clarification, export gate, region confirmation and revision passed.')
} finally {await browser.close()}
