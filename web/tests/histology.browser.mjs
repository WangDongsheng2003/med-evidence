// Exercise native tiling and consent with a geometric sample. With no local
// weights, simulate the status only and verify that the real server refuses.
import assert from 'node:assert/strict'
import {mkdirSync, writeFileSync} from 'node:fs'
import {chromium} from 'playwright-core'

const base=new URL(process.env.WORKBENCH_URL || 'http://127.0.0.1:8024')
assert.ok(['localhost','127.0.0.1'].includes(base.hostname))
const browser=await chromium.launch({channel:process.env.BROWSER_CHANNEL || 'chrome'})
const save=process.env.SAVE_HISTOLOGY_DEMO==='1'
try {
  const page=await browser.newPage({viewport:{width:390,height:844}})
  const click=name=>page.getByRole('button',{name,exact:true}).click()
  const errors=[],sent=[]
  let ready=false, simulate=false
  page.on('pageerror',e=>errors.push(e.message))
  await page.route('**/*',async route=>{
    const req=route.request(),url=new URL(req.url())
    if (url.origin!==base.origin) return route.abort()
    if (url.pathname==='/assistant/tools') {
      const response=await route.fetch()
      const data=await response.json()
      const tool=data.tools.find(t=>t.id==='histology')
      ready=tool.ready
      if (simulate) Object.assign(tool,{ready:true,note:''})
      return route.fulfill({json:data})
    }
    if(req.method()==='POST') sent.push({path:url.pathname,body:req.postDataJSON()})
    return route.continue()
  })
  await page.goto(new URL('/#assistant',base).href)
  await page.getByText('本地服务在线',{exact:true}).waitFor({state:'attached'})
  const raw=await page.evaluate(()=>{
    const c=document.createElement('canvas')
    c.width=672
    c.height=224
    const ctx=c.getContext('2d')
    for (let i=0;i<3;i++){
      ctx.fillStyle=i===0?'#bd7397':'#e0bdd7'
      ctx.fillRect(i*224,0,224,224)
      ctx.fillStyle='#6b407b'
      ctx.fillRect(i*224+20,16,28,35)
    }
    return c.toDataURL().split(',')[1]
  })
  const picker=page.getByRole('checkbox',{name:/确认是 H&E/})
  if(save) {
    mkdirSync('../local/mdt-demo',{recursive:true})
    writeFileSync('../local/mdt-demo/synthetic-fields.png',Buffer.from(raw,'base64'))
  }
  async function open(){
    await click('MDT 会诊')
    await page.getByLabel('会诊问题').fill('检索病理图相似视野')
    await page.getByLabel('病理科图片').setInputFiles({name:'geometry.png',mimeType:'image/png',buffer:Buffer.from(raw,'base64')})
    await page.locator('.he-picker small').filter({hasNotText:'检查病理模型'}).waitFor()
    assert.ok(await page.getByRole('button',{name:'开始会诊'}).isDisabled())
    assert.ok(await page.evaluate(()=>document.querySelector('dialog').scrollWidth<=document.querySelector('dialog').clientWidth))
  }
  await open()
  if (!ready) {
    assert.ok(await picker.isDisabled())
    await page.keyboard.press('Escape')
    simulate=true
    await open()
  }
  await picker.check()
  await click('参考视野 2')
  assert.equal(await page.getByRole('button',{name:'参考视野 2'}).getAttribute('aria-pressed'),'true')
  assert.equal(sent.length,0)
  await click('开始会诊')
  await page.locator('.case-result,[role=alert]').first().waitFor({timeout:300000})
  assert.deepEqual(sent.map(r=>r.path),['/assistant/mdt'])
  const {histology,sources}=sent[0].body
  assert.equal(histology.anchor,1)
  assert.equal(histology.tiles.length,3)
  assert.equal(histology.tiles[1],histology.tiles[2])
  assert.notEqual(histology.tiles[0],histology.tiles[1])
  assert.equal(Buffer.from(histology.tiles[0],'base64').length,224*224*3)
  assert.deepEqual(sources.map(s=>s.tool),['slide'])
  assert.doesNotMatch(JSON.stringify(sent),/geometry\.png/)
  if(ready) {
    assert.equal(simulate,false)
    assert.equal(await page.locator('.he-matches img').count(),3)
    const labels=await page.locator('.he-matches figcaption').allTextContents()
    assert.match(labels[0],/视野 2 · 参考 · 左上角 \(224, 0\)/)
    assert.match(labels[1],/视野 3 · 相似度 1\.0000（与参考像素相同）/)
    assert.match(labels[2],/视野 1 · 相似度/)
    assert.doesNotMatch(labels[2],/像素相同/)
    assert.equal(await page.locator('.case-result > details:not(.he-matches)').count(),2)
    assert.match(await page.locator('.case-result').innerText(),/2 个角色 · 1 轮 · 1 次意见投递/)
    console.log(labels,await page.locator('.he-matches summary').innerText(),await page.locator('.case-agenda > details > summary').innerText())
    if(save) {
      await page.setViewportSize({width:1440,height:930})
      await page.locator('.assistant-list').evaluate(el=>{el.style.height='auto'})
      await page.locator('.case-result').screenshot({path:'../local/mdt-demo/histology-result.png'})
    }
  } else {
    assert.equal(await page.locator('.case-result').count(),0)
    assert.match(await page.getByRole('alert').innerText(),/模型|权重|校验|phikon/i)
  }
  assert.deepEqual(errors,[])
  console.log(ready?'Real local field retrieval OK':'Grid, consent, narrow screen and missing checkpoint refusal OK')
} finally {await browser.close()}
