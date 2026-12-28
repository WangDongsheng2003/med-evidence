// Optional local smoke test. Supply one de-identified thyroid ultrasound JPEG as argv[2].
import assert from 'node:assert/strict'
import {readFileSync} from 'node:fs'
import {chromium} from 'playwright-core'

const base=new URL(process.env.WORKBENCH_URL || 'http://127.0.0.1:8024')
assert.ok(['localhost','127.0.0.1'].includes(base.hostname))
const buffer=readFileSync(process.argv[2])
assert.ok(buffer[0]===255 && buffer[1]===216)
const browser=await chromium.launch({channel:process.env.BROWSER_CHANNEL || 'chrome'})
const page=await browser.newPage()
const errors=[]
let calls=0
const label=name=>page.getByLabel(name,{exact:true})
const click=name=>page.getByRole('button',{name,exact:true}).click()
page.on('pageerror',e=>errors.push(e.message))
await page.route('**/*',route=>{
  const req=route.request(),url=new URL(req.url())
  if (url.origin!==base.origin) return route.abort()
  if (req.method()==='POST' && url.pathname==='/segment') calls++
  return route.continue()
})
try {
  await page.goto(new URL('/#assistant',base).href)
  await page.getByText('本地服务在线',{exact:true}).waitFor({state:'attached'})
  await click('MDT 会诊')
  await label('超声科图片').setInputFiles({name:'image.jpg',mimeType:'image/jpeg',buffer})
  for (const i of [0,1,2]) {
    if (i) await click('补充会诊')
    await label('会诊问题').fill(i===2?'重新分割，核对尺寸。':'核对超声测量尺寸。')
    const approved=page.getByRole('checkbox',{name:/确认是甲状腺超声/})
    assert.equal(await approved.isChecked(),false)
    await approved.check()
    await click('开始会诊')
    const report=page.locator('.case-result').nth(i)
    await report.waitFor({timeout:200000})
    assert.match(await report.innerText(),/px/)
    await report.locator('.case-agenda > details > summary').click()
    await report.locator('.case-performance summary').click()
    const details=await report.locator('.case-performance').innerText()
    assert.ok(details.includes('超声分割与测量 · '+(i===1?'复用':'完成')))
    console.log('revision',i+1,'cumulative segmentation requests',calls)
    assert.equal(calls,i===2?2:1)
  }
  assert.deepEqual(errors,[])
} finally {await browser.close()}
