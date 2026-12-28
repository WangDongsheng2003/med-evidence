// Optional live smoke test. Only a generated geometric DICOM fixture may be supplied.
import assert from 'node:assert/strict'
import {chromium} from 'playwright-core'

const base=new URL(process.env.WORKBENCH_URL || 'http://127.0.0.1:8024')
assert.ok(['localhost','127.0.0.1'].includes(base.hostname))
const browser=await chromium.launch({channel:process.env.BROWSER_CHANNEL || 'chrome'})
const page=await browser.newPage({viewport:{width:1280,height:850}})
const button=name=>page.getByRole('button',{name,exact:true})
const label=name=>page.getByLabel(name,{exact:true})
const errors=[]
page.on('pageerror',e=>errors.push(e.message))
page.on('dialog',dialog=>dialog.accept())
await page.route('**/*',route=>new URL(route.request().url()).origin===base.origin?route.continue():route.abort())
async function open() {
  await page.goto(new URL('/#assistant',base).href)
  await page.getByText('本地服务在线',{exact:true}).waitFor({state:'attached'})
}
try {
  await open()
  await button('MDT 会诊').click()
  await label('会诊问题').fill('比较两期超声报告尺寸')
  const text='病例号 C01，检查日期 2026-03-01。目标号 A1，甲状腺左叶结节 14 × 9 mm。'
  if (process.env.TEST_OCR) {
    const raw=await page.evaluate(()=>{
      const canvas=document.createElement('canvas')
      canvas.width=840
      canvas.height=160
      const ctx=canvas.getContext('2d')
      ctx.fillStyle='white'
      ctx.fillRect(0,0,840,160)
      ctx.font='40px sans-serif'
      ctx.fillStyle='black'
      ctx.fillText('模拟检查记录 2026-03-01',30,80)
      return canvas.toDataURL().split(',')[1]
    })
    await page.getByText('从扫描件识别文字（本机 OCR）',{exact:true}).click()
    await label('报告扫描件').setInputFiles({name:'example.png',mimeType:'image/png',buffer:Buffer.from(raw,'base64')})
    const draft=label('报告识别草稿')
    await draft.waitFor()
    assert.ok((await draft.inputValue()).length)
    const verify=page.getByRole('checkbox',{name:/已对照原件/})
    await verify.check()
    await draft.fill(text)
    assert.ok(await button('加入病例资料').isDisabled())
    await verify.check()
    await button('加入病例资料').click()
    await label('资料 1 归属').selectOption('ultrasound')
  } else await label('超声科资料').fill(text)
  const prior=label('既往超声科报告')
  await prior.locator('..').locator('summary').click()
  await prior.fill('病例号 C01，检查日期 2026-01-02。目标号 A1，甲状腺左叶结节 1.2 × 0.8 cm。')
  await button('开始会诊').click()
  const report=page.locator('.case-result').first()
  await report.waitFor({timeout:110000})
  assert.match(await report.textContent(),/差值 \+2\.0 mm/)
  if (process.env.TEST_OCR) assert.match(await report.textContent(),/OCR 转录/)
  console.log('paired report ok, OCR:',!!process.env.TEST_OCR)
  if (process.env.SYNTHETIC_DCM) {
    await page.reload()
    await label('选择助手附件').setInputFiles(process.env.SYNTHETIC_DCM)
    await button('使用第 1 层').click()
    await button('框选目标').click()
    const area=page.locator('svg[aria-label="拖动框选目标"]')
    await area.scrollIntoViewIfNeeded()
    const box=await area.boundingBox()
    await page.mouse.move(box.x+.17*box.width,box.y+.19*box.height)
    await page.mouse.down()
    await page.mouse.move(box.x+.65*box.width,box.y+.76*box.height)
    await page.mouse.up()
    await button('使用选区').click()
    await button('框选分割并测量').click()
    await button('查看计划').click()
    await button('确认并执行').click()
    await report.waitFor({timeout:120000})
    assert.match(await report.textContent(),/DICOM PixelSpacing/)
    assert.match(await report.textContent(),/面积 [\d.]+ mm²/)
    console.log('DICOM to mask to mm ok')
  }
  await page.reload()
  const png=await page.evaluate(()=>{
    const canvas=document.createElement('canvas')
    canvas.width=640
    canvas.height=480
    const ctx=canvas.getContext('2d')
    ctx.fillStyle='#fff'
    ctx.fillRect(0,0,640,480)
    ctx.fillStyle='#202020'
    ctx.beginPath()
    ctx.arc(320,240,100,0,Math.PI*2)
    ctx.fill()
    ctx.fillRect(160,60,320,3)
    return canvas.toDataURL().split(',')[1]
  })
  await label('选择助手附件').setInputFiles({name:'disc.png',mimeType:'image/png',buffer:Buffer.from(png,'base64')})
  await button('标尺校准').click()
  const ruler=page.locator('svg[aria-label="选择标尺两端"]')
  const rect=await ruler.boundingBox()
  for (const x of [.25,.75]) await ruler.click({position:{x:x*rect.width,y:rect.height/8}})
  await page.getByRole('spinbutton',{name:/实际间距/}).fill('32')
  assert.ok(await button('使用标定').isDisabled())
  await page.getByRole('checkbox',{name:/已确认单位/}).check()
  await button('使用标定').click()
  await button('修改标定').click()
  await button('仅用像素').click()
  await button('标尺校准').waitFor()
  console.log('manual scale confirmation and reset ok')
  assert.deepEqual(errors,[])
} catch(err) {
  console.error(errors,(await page.locator('body').innerText()).slice(-900))
  throw err
} finally {
  await browser.close()
}
