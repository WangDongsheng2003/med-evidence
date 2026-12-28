// Check the request at the confirmation boundary without launching inference.
import assert from 'node:assert/strict'
import {chromium} from 'playwright-core'

const base = new URL(process.env.WORKBENCH_URL || 'http://127.0.0.1:8024')
assert.ok(['localhost','127.0.0.1'].includes(base.hostname))
const browser = await chromium.launch({channel:process.env.BROWSER_CHANNEL || 'chrome'})
const page = await browser.newPage({viewport:{width:390,height:844}})
const click = name => page.getByRole('button',{name,exact:true}).click()
const field = name => page.getByLabel(name,{exact:true})
const rejected = []
page.on('pageerror', () => rejected.push('script'))
await page.route('**/*', route => {
  const uri = new URL(route.request().url())
  if (uri.origin !== base.origin) {
    rejected.push('network')
    return route.abort()
  }
  if (uri.pathname==='/assistant/mdt') return route.fulfill({status:409,json:{detail:'计划检查已完成'}})
  return route.continue()
})
try {
  await page.goto(new URL('/#assistant',base).href)
  await page.getByText('本地服务在线',{exact:true}).waitFor({state:'attached'})
  await click('对话设置')
  await click('单次问答')
  const collection = field('知识库')
  await collection.locator('option').nth(1).waitFor({state:'attached'})
  await collection.selectOption({index:1})
  const source = field('文献来源')
  await source.selectOption({index:1})
  const scope = {collection:await collection.inputValue(),source:await source.inputValue()}
  const title = await source.locator('option:checked').textContent()
  assert.match(scope.source,/^[a-f0-9]{64}$/)
  await click('应用设置')
  await field('选择助手附件').setInputFiles({name:'record.txt',mimeType:'text/plain',
    buffer:Buffer.from('病理报告。收到标本，编号 A1。')})
  await field('移除附件').waitFor()
  await field('助手任务').fill('请核对这份病理报告，结合指南生成一份综合报告')
  await click('查看计划')
  const dialog = page.locator('dialog')
  assert.ok((await dialog.innerText()).includes(title))
  assert.ok(await dialog.evaluate(el => el.scrollWidth<=el.clientWidth+1))
  const sent = page.waitForRequest(r => new URL(r.url()).pathname==='/assistant/mdt')
  await click('确认并执行')
  assert.deepEqual((await sent).postDataJSON().reference_scope,scope)
  assert.deepEqual(rejected,[])
  console.log('Scoped document retained on attachment and submitted after confirmation')
} finally {
  await browser.close()
}
