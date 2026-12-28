// Local integration smoke test. Synthetic pixels exercise the runtime only.
import assert from 'node:assert/strict'
import {chromium} from 'playwright-core'
import {mkdirSync,writeFileSync} from 'node:fs'

function volume(spacing=[.703125,.703125,1.25]) {
  const input=Buffer.alloc(352+64*64*32*2)
  input.writeInt32LE(348)
  ;[3,64,64,32,1,1,1,1].forEach((n,i)=>input.writeInt16LE(n,40+i*2))
  input.writeInt16LE(4,70)
  input.writeInt16LE(16,72)
  input.writeFloatLE(1,76)
  spacing.forEach((s,i)=>{
    input.writeFloatLE(s,80+i*4)
    input.writeFloatLE(s,280+i*20)
  })
  input.writeFloatLE(352,108)
  input.writeFloatLE(1,112)
  input[123]=2
  input.writeInt16LE(1,254)
  input.write('n+1\0',344)
  for(let z=0;z<32;z++) for(let y=0;y<64;y++) for(let x=0;x<64;x++) {
    let value=(x-31)**2+(y-30)**2<460?30:-1000
    if(x>=25 && x<42 && y>=24 && y<37 && z>=6 && z<26) value=-650
    if(x>=32 && x<38 && y>=28 && y<34 && z>=13 && z<18) value=100
    input.writeInt16LE(value,352+2*(x+64*y+4096*z))
  }
  return input
}

const base=new URL(process.env.WORKBENCH_URL || 'http://127.0.0.1:8024')
assert.ok(['127.0.0.1','localhost'].includes(base.hostname))
const browser=await chromium.launch({channel:process.env.BROWSER_CHANNEL || 'chrome'})
const p=await browser.newPage({viewport:{width:1440,height:930}})
const errors=[],requests=[]
p.setDefaultTimeout(30000)
p.on('pageerror',e=>errors.push(e.message))
p.on('dialog',d=>d.accept())
await p.route('**/*',route=>{
  const req=route.request(),url=new URL(req.url())
  if(url.origin!==base.origin) return route.abort()
  if(url.pathname==='/assistant/mdt') requests.push(req.postDataJSON())
  return route.continue()
})
const click=name=>p.getByRole('button',{name,exact:true}).click()
const upload=p.getByLabel('选择助手附件')
const mode=p.getByLabel('放射科工具')
async function run(question,key,count,retry=false,prior=null) {
  await p.getByLabel('助手任务',{exact:true}).fill(question)
  await click('配置会诊')
  assert.equal(await mode.inputValue(),key)
  assert.ok(await p.getByRole('button',{name:'开始会诊'}).isDisabled())
  if (retry) {
    await p.getByLabel('分割分辨率').selectOption('3')
    const consent=p.getByRole('checkbox',{name:/允许用 6 mm 重试一次/})
    assert.equal(await consent.isChecked(),false)
    await consent.check()
    assert.ok(await p.getByRole('button',{name:'开始会诊'}).isDisabled())
  }
  await p.getByRole('checkbox',{name:/确认是/}).check()
  if (prior) {
    await p.locator('summary').filter({hasText:'对照既往影像'}).click()
    await p.getByLabel('既往影像',{exact:true}).setInputFiles(prior)
    assert.ok(await p.getByRole('button',{name:'开始会诊'}).isDisabled())
    await p.getByRole('checkbox',{name:/确认是同一病例/}).check()
  }
  await click('开始会诊')
  await p.locator('.case-result,.assistant-error').first().waitFor({timeout:300000})
  const text=await p.locator('.assistant-list').innerText()
  assert.match(text,/2 个角色 · 1 轮 · 1 次意见投递/)
  assert.equal(await p.locator('.rad-reading').count(),count)
  assert.equal(requests.at(-1).imaging.mode,key)
  assert.equal(requests.at(-1).imaging.confirmed,true)
  assert.ok(!requests.at(-1).sources.some(r=>['cxr','anatomy','lung'].includes(r.tool)))
  console.log(key,await p.locator('.rad-reading summary').allTextContents())
}
try {
  await p.goto(new URL('/#assistant',base).href)
  await p.getByText('本地服务在线',{exact:true}).waitFor({state:'attached'})
  const synthetic=volume()
  const keep=process.env.SAVE_RAD_DEMO==='1'
  if(keep) {
    mkdirSync('../local/radiology-demo',{recursive:true})
    writeFileSync('../local/radiology-demo/synthetic-ct.nii',synthetic)
  }
  await upload.setInputFiles({name:'sample.nii',mimeType:'application/octet-stream',buffer:synthetic})
  await click('使用第 17 层')
  await p.getByLabel('移除附件').waitFor()
  await p.getByRole('dialog').waitFor({state:'hidden'})
  await run('模拟数据，分割 CT 解剖结构并检测肺结节候选','both',2)
  assert.ok(requests[0].imaging.token && !requests[0].imaging.image)
  const preview=p.locator('.rad-reading').filter({hasText:'肺结节候选检测'})
  await preview.locator('summary').click()
  assert.ok(await preview.locator('img').isVisible())
  assert.match(await preview.innerText(),/第 \d+ 层/)
  if (keep) {
    await p.locator('.assistant-list').evaluate(el=>{el.style.height='auto'})
    await p.locator('.case-result').screenshot({path:'../local/radiology-demo/result.png'})
  }
  await click('新任务')
  const sample=await p.evaluate(()=>{
    const canvas=document.createElement('canvas')
    canvas.width=canvas.height=256
    const ctx=canvas.getContext('2d')
    const gradient=ctx.createLinearGradient(0,0,256,256)
    gradient.addColorStop(0,'black')
    gradient.addColorStop(1,'white')
    ctx.fillStyle=gradient
    ctx.fillRect(0,0,256,256)
    return canvas.toDataURL().split(',')[1]
  })
  await upload.setInputFiles({name:'synthetic.png',mimeType:'image/png',buffer:Buffer.from(sample,'base64')})
  await p.getByLabel('移除附件').waitFor()
  // Identical synthetic pixels in both periods should produce exactly zero change.
  await run('模拟数据，分析正位胸片标签','cxr',2,false,{name:'prior.png',mimeType:'image/png',buffer:Buffer.from(sample,'base64')})
  await p.locator('.rad-reading summary').first().click()
  assert.equal(await p.locator('.rad-reading li').count(),36)
  assert.ok(requests[1].previous_imaging.image)
  assert.equal(await p.locator('[aria-label="两期影像对照"] summary').filter({hasText:'差值 +0.000'}).count(),18)
  assert.ok(requests[1].imaging.image && !requests[1].imaging.token)
  if (process.env.CHECK_CT_RETRY==='1') {
    await click('新任务')
    // A 132 × 132 × 130 grid at 3 mm exceeds the sampling limit. 6 mm fits.
    await upload.setInputFiles({name:'large.nii',mimeType:'application/octet-stream',buffer:volume([6.25,6.25,12.5])})
    await click('使用第 17 层')
    await p.getByLabel('移除附件').waitFor()
    await p.getByRole('dialog').waitFor({state:'hidden'})
    await run('模拟数据，分割 CT 解剖结构','anatomy',1,true)
    assert.equal(requests.at(-1).imaging.allow_coarser,true)
    assert.equal(requests.at(-1).imaging.resolution,3)
    assert.match(await p.locator('.rad-reading summary').innerText(),/按授权改用 6 mm/)
    assert.match(await p.locator('.case-result').innerText(),/本次结果仅按 6 mm 标注/)
    if (keep) {
      await p.locator('.assistant-list').evaluate(el=>{el.style.height='auto'})
      await p.locator('.case-result').screenshot({path:'../local/radiology-demo/retry.png'})
    }
  }
  assert.deepEqual(errors,[])
} catch(e) {
  console.log((await p.locator('body').innerText()).slice(-530),errors)
  throw e
} finally {await browser.close()}

