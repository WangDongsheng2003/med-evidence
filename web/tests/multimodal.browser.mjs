// Live workstation smoke test. Produce a tiled TIFF from a deterministic grid in memory.
import assert from 'node:assert/strict'
import {execFileSync} from 'node:child_process'
import {chromium} from 'playwright-core'

const base=new URL(process.env.WORKBENCH_URL || 'http://127.0.0.1:8024')
assert.ok(['localhost','127.0.0.1'].includes(base.hostname))
const script=[
  'import sys, io, numpy as np, tifffile',
  'a=np.indices((512,768)).sum(axis=0)',
  'rgb=np.stack([160+a%90,80+a%130,130+a%100],axis=-1).astype("uint8")',
  'buf=io.BytesIO()',
  'tifffile.imwrite(buf,rgb,tile=(128,128),photometric="rgb",metadata=None)',
  'sys.stdout.buffer.write(buf.getvalue())'
].join('\n')
const buffer=execFileSync(process.env.TEST_PYTHON || 'python',['-B','-c',script],{maxBuffer:2**21})
const browser=await chromium.launch({channel:process.env.BROWSER_CHANNEL || 'chrome'})
const page=await browser.newPage({viewport:{width:390,height:844}})
const errors=[],calls=[]
const click=name=>page.getByRole('button',{name,exact:true}).click()
page.on('pageerror',e=>errors.push(e.message))
await page.route('**/*',route=>{
  const req=route.request(),url=new URL(req.url())
  if (url.origin!==base.origin) return route.abort()
  if (req.method()==='POST') calls.push(url.pathname)
  return route.continue()
})
try {
  await page.goto(new URL('/#assistant',base).href)
  await page.getByText('本地服务在线',{exact:true}).waitFor({state:'attached'})
  await click('MDT 会诊')
  await page.getByLabel('会诊问题').fill('核对两期检验和病理相似视野')
  await page.getByLabel('临床科资料').fill('检验日期 2026-01-02。主诉：模拟记录。TSH 2.45 mIU/L。')
  await page.getByText('对照既往检验（可选）').click()
  await page.getByLabel('既往临床记录').fill('检验日期 2025-03-28。TSH 1.80 mIU/L。')
  await page.getByText('大切片分区取样（可选）').click()
  await page.getByLabel('病理大切片').setInputFiles({name:'test.tif',mimeType:'image/tiff',buffer})
  assert.ok(!calls.includes('/assistant/slide-fields'))
  await click('已脱敏，读取切片')
  await page.locator('.slide-grid button').first().waitFor()
  assert.equal(await page.locator('.slide-grid button').count(),6)
  const tile=page.locator('.slide-grid button').nth(1)
  await tile.click()
  const point=await tile.innerText()
  assert.ok(await page.getByRole('button',{name:'开始会诊'}).isDisabled())
  await page.getByRole('checkbox',{name:/确认是 H&E 切片/}).check()
  assert.ok(await page.locator('dialog').evaluate(el=>el.scrollWidth<=el.clientWidth))
  await click('开始会诊')
  const report=page.locator('.case-result')
  await report.waitFor({timeout:240000})
  assert.ok((await report.locator('.he-matches').innerText()).includes('('+point.trim()+')'))
  const lab=report.locator('[aria-label="检验记录"]')
  assert.match(await lab.innerText(),/差值 \+0.65 mIU\/L/)
  await lab.locator('summary').click()
  assert.match(await lab.innerText(),/2025-03-28/)
  assert.match(await lab.innerText(),/2026-01-02/)
  assert.deepEqual(calls,['/assistant/slide-fields','/assistant/mdt'])
  assert.deepEqual(errors,[])
  console.log('Local 6-field TIFF, Phikon-v2 reference coordinates and lab provenance OK')
} catch(error) {
  console.log((await page.locator('body').innerText()).slice(-540),errors,calls)
  throw error
} finally {await browser.close()}
