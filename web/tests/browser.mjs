// Run against a local service with the sample manual and a configured model.
import assert from 'node:assert/strict'
import { fileURLToPath } from 'node:url'
import { chromium } from 'playwright-core'

const base = process.env.WORKBENCH_URL || 'http://127.0.0.1:8000'
assert.ok(['127.0.0.1', 'localhost'].includes(new URL(base).hostname))
const browser = await chromium.launch({
  channel: process.env.BROWSER_CHANNEL || 'chrome',
  headless: true,
})
try {
  const page = await browser.newPage({ viewport: { width: 1366, height: 870 } })
  page.setDefaultTimeout(60000)
  const errors = []
  page.on('pageerror', (err) => errors.push(err.message))
  const click = (name) => page.getByRole('button', { name, exact: true }).click()
  const nav = (name) => page.getByRole('link', { name, exact: true }).click()
  const layout = async () =>
    assert.equal(
      await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth),
      true,
    )
  await page.goto(new URL('#measure',base).href)
  await page.locator('.stat strong').filter({ hasText: '15,292' }).waitFor()
  assert.equal(await page.locator('.stat strong').nth(1).innerText(), '3,823')
  await click('放大')
  assert.equal(await page.locator('.zoom').innerText(), '125%')
  await click('适应窗口')
  await click('显示网格')
  await click('显示网格')
  await page
    .getByLabel('选择掩膜文件')
    .setInputFiles(fileURLToPath(new URL('../../examples/mask.png', import.meta.url)))
  await page.getByText('32 × 32 px').waitFor()
  const row = page.getByLabel('像素间距行')
  assert.equal(await row.inputValue(), '')
  await click('开始测量')
  await page.locator('.results .hint').filter({ hasText: '缺少像素间距' }).waitFor()
  await row.fill('0.5')
  await click('开始测量')
  await page.getByRole('alert').filter({ hasText: '同时填写' }).waitFor()
  await page.getByLabel('像素间距列').fill('0.5')
  await click('开始测量')
  await page.locator('.stat strong').nth(1).filter({ hasText: /^25$/ }).waitFor()
  await click('查阅手册依据')
  await page.locator('.results .links button').first().click()
  await page.locator('dialog blockquote').filter({ hasText: '面积等于' }).waitFor()
  await click('关闭')
  await page.getByLabel('源图像尺寸高').fill('64')
  await click('开始测量')
  await page.locator('.results .hint').filter({ hasText: '不一致' }).waitFor()
  console.log('upload, zoom, measurement, evidence and mismatch OK')
  await nav('知识库')
  await page.locator('.pad .examples button').first().click()
  await page.locator('.hit button').first().click()
  await page.locator('dialog blockquote').filter({ hasText: '保留前景像素数' }).waitFor()
  await page.keyboard.press('Escape')
  await page.getByLabel('检索问题').fill('费用报销流程')
  await click('检索')
  await page.getByText('未找到相关片段', { exact: false }).waitFor()
  await nav('智能助手')
  await click('新任务')
  await click('对话设置')
  const id = await page.getByLabel('会话名').inputValue()
  await click('关闭')
  const send = async (question, n) => {
    await page.getByLabel('助手任务').fill(question)
    await click('执行')
    await page.locator('.assistant-answer .answer').nth(n).waitFor()
    assert.match(await page.locator('.assistant-answer .answer').nth(n).innerText(), /间距/)
  }
  await send('像素间距缺失时保留什么？', 0)
  await send('这种情况下还能输出平方毫米面积吗？', 1)
  await page.reload()
  await page.locator('.assistant-answer .answer').nth(1).waitFor()
  await click('对话设置')
  assert.equal(await page.getByLabel('会话名').inputValue(), id)
  await click('关闭')
  await page.locator('.assistant-answer .links button').last().click()
  await page.locator('dialog blockquote').waitFor()
  await click('关闭')
  await click('对话设置')
  await click('单次问答')
  await click('应用设置')
  await send('像素间距缺失时保留什么？', 0)
  console.log('search, no hits, agent follow-up, restored citations and ask OK')
  for (const width of [1366, 820, 390, 360]) {
    await page.setViewportSize({ width, height: 820 })
    for (const name of ['知识检索', '智能助手', '影像测量']) {
      if (name === '影像测量') {
        await click('更多工具')
        await page.locator('dialog a[href="#measure"]').click()
      } else await nav(name === '知识检索' ? '知识库' : name)
      await page.getByRole('heading', { name, exact: true }).waitFor()
      await layout()
    }
  }
  await click('使用指南')
  await page.locator('dialog').waitFor()
  await click('关闭')
  assert.deepEqual(errors, [])
  console.log('responsive layouts and help OK')
} finally {
  await browser.close()
}
