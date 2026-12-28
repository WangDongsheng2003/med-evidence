import assert from 'node:assert/strict'
import { chromium } from 'playwright-core'

const base = new URL(process.env.WORKBENCH_URL || 'http://127.0.0.1:8000')
assert.ok(['127.0.0.1','localhost'].includes(base.hostname))
const browser = await chromium.launch({channel:process.env.BROWSER_CHANNEL || 'chrome'})
try {
  const page = await browser.newPage()
  page.setDefaultTimeout(6500)
  const errors = [], sent = [], histories = []
  page.on('pageerror',err=>errors.push(err.message))
  await page.route('**/*',route=>{
    const request = route.request()
    const {pathname,origin,searchParams} = new URL(request.url())
    if (origin !== base.origin) return route.abort()
    const json = value=>route.fulfill({json:value})
    if (pathname === '/health') return json({managed:true,benchmark:true,intent_routing:true})
    if (pathname === '/assistant/intent') {
      const {question} = request.postDataJSON()
      return json({intent:question==='你好' ? 'chat' : 'answer'})
    }
    if (pathname === '/assistant/chat/preview') {
      const {question,history} = request.postDataJSON()
      assert.deepEqual(history,[])
      return json({chat:true,configured:true,model:'test',data:{question,history},confirmation:'chat'})
    }
    if (pathname === '/assistant/chat') {
      const body = request.postDataJSON()
      assert.equal(body.confirmation,'chat')
      assert.equal(request.headers()['x-deepseek-key'],undefined)
      sent.push(body)
      return json({message:'你好，欢迎使用。'})
    }
    if (pathname === '/documents') return json({documents:[]})
    if (pathname === '/qa/history') {
      histories.push(searchParams.get('session'))
      return json({turns:[]})
    }
    if (pathname === '/qa/preview') {
      assert.equal(request.headers()['x-deepseek-key'],undefined)
      return json({model:'test',data:{question:request.postDataJSON().question,evidence:[{id:1,text:'授权样例'}]},
        confirmation:'confirmed'})
    }
    if (pathname === '/qa/stream') {
      const body = request.postDataJSON()
      if (body.provider === 'deepseek') {
        assert.equal(body.confirmation,'confirmed')
        assert.ok(request.headers()['x-deepseek-key'])
      } else assert.equal(request.headers()['x-deepseek-key'],undefined)
      sent.push(body)
      return route.fulfill({contentType:'text/event-stream',body:
        'event: done\ndata: {"answer":"回答完成","citations":[]}\n\n'})
    }
    if (request.method()==='POST') return route.abort()
    return route.continue()
  })
  await page.goto(base.href)
  const click = name => page.getByRole('button',{name,exact:true}).click()
  const task = page.getByLabel('助手任务')
  await task.waitFor()
  assert.deepEqual(await page.locator('nav > *').allTextContents(),['智能助手','知识库','任务历史'])
  for (const width of [360,820,1366,1440,1920]) {
    await page.setViewportSize({width,height:850})
    assert.ok(await page.locator('nav').evaluate(nav => nav.scrollWidth<=nav.clientWidth && nav.scrollHeight<=nav.clientHeight))
  }
  for (const q of ['如何记录面积？','这种情况下呢？']) {
    await task.fill(q)
    await click('执行')
    await page.getByRole('button',{name:'执行',exact:true}).waitFor()
  }
  assert.ok(sent[0].session)
  assert.equal(sent[0].session,sent[1].session)
  await click('保存任务')
  await page.getByLabel('任务名称').fill('问答测试')
  await click('保存到本机')
  await page.getByText('另存版本 · V1').waitFor()
  await click('任务历史')
  await page.getByText('问答测试').click()
  await click('查看记录')
  page.once('dialog',d=>d.accept())
  await click('继续文献对话')
  await page.getByRole('button',{name:'执行',exact:true}).waitFor()
  assert.equal(histories.at(-1),sent[0].session)
  await click('对话设置')
  await page.getByLabel('对话模型').selectOption('deepseek')
  await click('载入会话')
  await task.fill('预览测试')
  await click('预览')
  await page.getByText(/授权样例/).waitFor()
  await click('取消')
  await page.getByRole('button',{name:'预览',exact:true}).waitFor()
  assert.equal(await task.inputValue(),'预览测试')
  assert.equal(sent.length,2)
  await click('重试未完成步骤')
  await page.getByLabel('DeepSeek API 密钥').fill('x'.repeat(20))
  await click('确认并发送')
  await page.getByText('回答完成',{exact:true}).waitFor()
  await task.fill('再次确认')
  await click('预览')
  await page.getByText(/授权样例/).waitFor()
  assert.equal(sent.length,3)
  await click('取消')
  await task.fill('你好')
  await click('预览')
  await page.getByText(/本机加密密钥/).waitFor()
  assert.equal(await page.getByLabel('DeepSeek API 密钥').count(),0)
  assert.equal(sent.length,3)
  await click('确认并发送')
  await page.getByText('你好，欢迎使用。').waitFor()
  assert.equal(sent.length,4)
  assert.deepEqual(errors,[])
  console.log('Unified navigation, session restoration, local QA and mocked per-turn cloud consent OK')
} finally { await browser.close() }
