import assert from 'node:assert/strict'
import {readFileSync} from 'node:fs'
import { fileURLToPath } from 'node:url'
import { chromium } from 'playwright-core'

const base = new URL(process.env.WORKBENCH_URL || 'http://127.0.0.1:8000')
assert.ok(['localhost','127.0.0.1'].includes(base.hostname))
const browser = await chromium.launch({channel:process.env.BROWSER_CHANNEL || 'chrome'})
try {
  const page = await browser.newPage()
  const calls = [], errors = []
  page.setDefaultTimeout(8000)
  page.on('pageerror', e => errors.push(e.message))
  page.on('dialog', d => d.accept())
  await page.route('**/*', route => {
    const req = route.request()
    const {origin,pathname} = new URL(req.url())
    if (origin !== base.origin) return route.abort()
    const json = value => route.fulfill({json:value})
    if (pathname === '/health') return json({managed:true,benchmark:true})
    if (pathname === '/documents') return json({documents:[]})
    if (pathname === '/assistant/next') {
      const {approved,observations} = req.postDataJSON()
      const done = new Set(observations.map(o=>o.name))
      const refine = observations.some(o=>o.name==='search' && o.state==='empty') && !done.has('refine')
      return json({action:'call',name:refine ? 'refine' : approved.find(id=>!done.has(id)),via:'model'})
    }
    if (req.method() === 'POST') calls.push(pathname)
    if (pathname === '/reports/import') return json({text:'示例\n面积数据以原图为准。'})
    if (pathname === '/assistant/box') {
      const mask = readFileSync(new URL('../../examples/mask.png',import.meta.url),'base64')
      return json({mask,overlay:mask,area_pixels:100})
    }
    if (pathname === '/segment') {
      if (req.method() === 'GET') return json({ready:true,size:224})
      const scores = new Float32Array(224*224)
      for (let y=50;y<160;y++) scores.fill(0.9,y*224+60,y*224+135)
      return route.fulfill({contentType:'application/octet-stream',body:Buffer.from(scores.buffer)})
    }
    if (pathname === '/vision/ask') {
      const body = req.postDataJSON()
      if (body.history.length) assert.equal(body.history[0].answer,'已观察')
      return json({answer:'已观察',hits:[]})
    }
    if (pathname === '/search') {
      // Both the first lookup and its one automatic retry must fail before manual retry.
      if (calls.filter(path => path === pathname).length<=2) return route.fulfill({status:503,json:{detail:'离线'}})
      return json({hits:[]})
    }
    if (req.method()==='POST') return route.abort()
    return route.continue()
  })
  const click = name => page.getByRole('button',{name,exact:true}).click()
  const question = page.getByLabel('助手任务')
  const file = page.getByLabel('选择助手附件')
  const submit = async text => {
    await question.fill(text)
    await click('执行')
    await page.getByRole('button',{name:'执行',exact:true}).waitFor()
  }
  await page.goto(new URL('#assistant',base).href)
  await file.setInputFiles({name:'example.txt',mimeType:'text/plain',buffer:Buffer.from('面积数据以原图为准。')})
  await submit('面积数据')
  await page.getByText('第 2 行　面积数据以原图为准。',{exact:true}).waitFor()
  await submit('原图')
  assert.deepEqual(calls,['/reports/import'])
  await file.setInputFiles(fileURLToPath(new URL('../../examples/mask.png',import.meta.url)))
  await question.fill('帮我测量大小')
  await page.getByText(/通用看图需要先框选目标/).waitFor()
  await submit('描述图片')
  await submit('再描述一遍')
  await page.getByLabel('资料类型').selectOption('thyroid')
  await click('框选目标')
  const box = await page.getByLabel('拖动框选目标').boundingBox()
  await page.mouse.move(box.x+2,box.y+2)
  await page.mouse.down()
  await page.mouse.move(box.x+box.width-2,box.y+box.height-2)
  await page.mouse.up()
  await click('使用选区')
  await submit('框选分割并测量大小')
  await page.getByText(/面积 100 px²/).waitFor()
  await submit('测量框选结果')
  assert.equal(await page.locator('article').last().locator('.box-result line').count(),2)
  await submit('沿用结果生成观察草稿，不查文献')
  const record=page.locator('article').last()
  assert.match(await record.innerText(),/面积 100 px²/)
  assert.match(await record.locator('.box-report').innerText(),/特征\s+高宽比 1，灰度均值 255/)
  const exportButton=record.getByRole('button',{name:'导出观察草稿'})
  assert.ok(await exportButton.isDisabled())
  await record.getByRole('checkbox').check()
  assert.ok(await exportButton.isEnabled())
  const fileReady=page.waitForEvent('download')
  await exportButton.click()
  const saved = await fileReady
  assert.equal(saved.suggestedFilename(),'影像观察草稿.txt')
  const report = readFileSync(await saved.path(),'utf8')
  assert.match(report,/中心长短径 10 × 10 px，面积 100 px²/)
  assert.doesNotMatch(report,/base64|背景原文|mask\.png/)
  assert.equal(calls.filter(path=>path==='/assistant/box').length,1)
  await submit('分割并测量大小，查找相关指南')
  assert.equal(calls.filter(path=>path==='/search').length,2)
  await click('重试未完成步骤')
  await page.getByText(/未检索到相关原文/).waitFor()
  await submit('再测量大小')
  assert.deepEqual(calls,['/reports/import','/vision/ask','/vision/ask','/assistant/box','/segment','/search','/search','/search','/search'])
  for (const width of [360,820,1280,1440]) {
    await page.setViewportSize({width,height:850})
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth))
  }
  await click('保存任务')
  await page.getByLabel('任务名称').fill('连续分析')
  await click('保存到本机')
  await page.getByText('另存版本 · V1').waitFor()
  await page.getByRole('button',{name:'在超声原图中修正或标定 ↗'}).last().click()
  await page.getByLabel('分割阈值').waitFor()
  assert.equal(await page.getByRole('button',{name:'恢复全图'}).count(),1)
  assert.equal(calls.filter(t => t === '/segment').length,1)
  await page.reload()
  await click('任务历史')
  await page.getByText('连续分析').click()
  await click('查看记录')
  assert.match(await page.locator('.task-reading').innerText(),/px²/)
  assert.deepEqual(errors,[])
  console.log('Assistant: text reuse, vision history, scope, crop, retry, handoff and history OK')
} finally { await browser.close() }
