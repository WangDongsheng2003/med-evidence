// Offline case-level integration with a synthetic volume, two reports and one raster.
import {execFileSync} from 'node:child_process'
import assert from 'node:assert/strict'
import {chromium} from 'playwright-core'

const base=new URL(process.env.WORKBENCH_URL || 'http://127.0.0.1:8024')
assert.ok(['localhost','127.0.0.1'].includes(base.hostname))
const script=[
  'import sys,numpy as np,nibabel as nib',
  'x,y,z=np.indices((72,72,48))',
  'd=((x-36)/27)**2+((y-36)/22)**2+((z-22)/18)**2',
  'a=np.where(d<1,40+np.sin(x/6)*7+20*(d<.3),0).astype("float32")',
  'f=nib.Nifti1Image(a,np.diag([2,2,3,1]))',
  'f.header.set_xyzt_units("mm")',
  'sys.stdout.buffer.write(f.to_bytes())'
].join('\n')
const buffer=execFileSync(process.env.TEST_PYTHON || 'python',['-B','-c',script],{maxBuffer:2**21})
const browser=await chromium.launch({channel:process.env.BROWSER_CHANNEL || 'chrome'})
const page=await browser.newPage({viewport:{width:390,height:844}})
const click=name=>page.getByRole('button',{name,exact:true}).click()
const errors=[],calls=[]
page.on('pageerror',e=>errors.push(e.message))
page.on('dialog',dialog=>dialog.accept())
await page.route('**/*',route=>{
  const req=route.request(),url=new URL(req.url())
  if (url.origin!==base.origin) return route.abort()
  if (req.method()==='POST') calls.push(url.pathname)
  if (url.pathname==='/assistant/mdt') {
    const json=req.postDataJSON()
    if (json.imaging?.mode!=='mri' || json.imaging?.resolution!==3) errors.push('wrong MRI plan')
    if (json.sources.filter(s=>s.item).length!==4 || /private-|\.png|\.txt/.test(req.postData())) errors.push('unexpected files')
  }
  return route.continue()
})
try {
  await page.goto(new URL('/#assistant',base).href)
  await page.getByText('本地服务在线',{exact:true}).waitFor({state:'attached'})
  await page.getByLabel('选择助手附件').setInputFiles({name:'sample.nii',mimeType:'application/octet-stream',buffer})
  await click('使用第 25 层')
  await page.getByLabel('移除附件').waitFor()
  await page.getByRole('dialog').waitFor({state:'hidden'})
  await page.getByLabel('助手任务',{exact:true}).fill('模拟数据，分割 MRI 解剖结构并核对同期检查记录')
  await click('配置会诊')
  assert.equal(await page.getByLabel('放射科工具').inputValue(),'mri')
  await page.getByRole('checkbox',{name:/确认是同一序列的三维 MRI/}).check()
  const raw=await page.evaluate(()=>{
    const c=document.createElement('canvas')
    c.width=256
    c.height=256
    const ctx=c.getContext('2d')
    ctx.fillStyle='#888'
    ctx.fillRect(0,0,256,256)
    ctx.fillStyle='#333'
    ctx.fillRect(50,40,120,130)
    return c.toDataURL().split(',')[1]
  })
  await page.getByText('批量添加病例资料',{exact:true}).click()
  const doc=(i,text)=>({name:'private-'+i+'.txt',mimeType:'text/plain',buffer:Buffer.from(text)})
  await page.getByLabel('批量选择病例资料').setInputFiles([
    doc(1,'MRI报告。检查日期 2026-01-05。影像所见：模拟序列甲。'),
    doc(2,'放射科记录。报告日期 2026-01-06。影像所见：模拟序列乙。'),
    doc(3,'检验日期 2026-01-03。TSH 2.5 mIU/L。'),
    {name:'private-4.png',mimeType:'image/png',buffer:Buffer.from(raw,'base64')}
  ])
  await page.getByLabel('资料 4 归属').waitFor({timeout:180000})
  assert.equal(await page.getByLabel('资料 1 归属').inputValue(),'radiology')
  assert.equal(await page.getByLabel('资料 2 归属').inputValue(),'radiology')
  assert.equal(await page.getByLabel('资料 3 归属').inputValue(),'clinical')
  await page.getByLabel('资料 4 归属').selectOption('ultrasound')
  assert.ok(await page.locator('dialog').evaluate(e=>e.scrollWidth<=e.clientWidth+1))
  await click('开始会诊')
  const result=page.locator('.case-result')
  await result.waitFor({timeout:270000})
  await result.locator('.case-report-fold:not([open]) > summary').click()
  assert.match(await result.innerText(),/4 个角色/)
  assert.match(await result.locator('.rad-reading summary').innerText(),/TotalSegmentator MR/)
  assert.match(await result.locator('.case-index').innerText(),/影像与报告对照/)
  await result.locator('.case-index > details').first().locator('summary').first().click()
  assert.match(await result.locator('.case-index').innerText(),/2026-01-03/)
  assert.match(await result.locator('.case-index').innerText(),/资料 2/)
  assert.ok(calls.includes('/assistant/route') && calls.includes('/vision/ask'))
  const serial=(await result.locator('.case-index > b').innerText()).split(' · ')[0]
  await click('保存病例')
  await click('保存到本机')
  await page.getByText('已保存至任务历史 · V1',{exact:true}).waitFor()
  await page.reload()
  await page.getByText('本地服务在线',{exact:true}).waitFor({state:'attached'})
  await click('任务历史')
  await page.locator('.task-list summary').click()
  await click('查看记录')
  await click('恢复会诊')
  await page.getByText(/已恢复病例文字/).waitFor()
  assert.equal(await result.locator('.rad-reading img').count(),0)
  await page.getByLabel('选择本例影像').setInputFiles({name:'sample.nii',mimeType:'application/octet-stream',buffer})
  await click('使用第 25 层')
  await page.getByText(/将生成第 2 版/).waitFor()
  assert.ok((await page.locator('.case-revision').innerText()).includes(serial))
  assert.equal(await page.locator('.case-material').count(),3)
  assert.equal(await page.getByLabel('放射科工具').inputValue(),'mri')
  assert.ok(!await page.getByRole('checkbox',{name:/确认是同一序列的三维 MRI/}).isChecked())
  assert.deepEqual(errors,[])
  console.log('MRI 3 mm, duplicate specialty documents, route override and linked sources OK',calls)
} catch (e) {
  console.log((await page.locator('body').innerText()).slice(-800),errors,calls)
  throw e
} finally {await browser.close()}
