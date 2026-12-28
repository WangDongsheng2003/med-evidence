// Opt-in, local only. Supply de-identified folders with one thyroid ultrasound each.
// No file names, pixel data or case records are printed or persisted by this test.
import assert from 'node:assert/strict'
import {readdirSync,readFileSync} from 'node:fs'
import {join} from 'node:path'
import {chromium} from 'playwright-core'

const base=new URL(process.env.WORKBENCH_URL || 'http://127.0.0.1:8024')
assert.ok(['localhost','127.0.0.1'].includes(base.hostname))
const folders=JSON.parse(process.env.PAIRED_THYROID_FOLDERS || '[]')
assert.ok(folders.length,'请指定已确认的脱敏甲状腺超声目录。')
const browser=await chromium.launch({channel:process.env.BROWSER_CHANNEL || 'chrome'})
async function exercise(folder) {
  const photos=readdirSync(folder).filter(n=>/\.(png|jpe?g)$/i.test(n))
  assert.equal(photos.length,1)
  const page=await browser.newPage({viewport:{width:1366,height:900}})
  const label=name=>page.getByLabel(name,{exact:true})
  const button=name=>page.getByRole('button',{name,exact:true})
  const calls=[],errors=[]
  page.on('pageerror',e=>errors.push(e.name))
  await page.route('**/*',r=>{
    const req=r.request(),url=new URL(req.url())
    if(url.origin!==base.origin || /deepseek|cloud/.test(url.pathname)) {
      errors.push('unexpected destination')
      return r.abort()
    }
    if(req.method()==='POST') calls.push(url.pathname)
    return r.continue()
  })
  await page.goto(new URL('/#assistant',base).href)
  await page.getByText('本地服务在线',{exact:true}).waitFor({state:'attached'})
  const ext=photos[0].split('.').at(-1).toLowerCase()
  await label('选择助手附件').setInputFiles({
    name:'input.'+ext,mimeType:ext==='png'?'image/png':'image/jpeg',buffer:readFileSync(join(folder,photos[0]))
  })
  await label('助手任务').fill('请帮我分析一下这张图片')
  await button('查看计划').click({timeout:80000})
  await label('补充或修改计划').fill('是甲状腺超声，继续')
  await button('更新计划').click()
  const allow=page.getByRole('checkbox',{name:/确认是甲状腺/})
  await allow.waitFor()
  assert.equal(await label('第 1 份资料科室').inputValue(),'ultrasound')
  assert.ok(!await allow.isChecked())
  assert.ok(await button('确认并执行').isDisabled())
  assert.ok(!calls.includes('/segment'))
  await allow.check()
  if(await label('计划检索词').count()) await label('计划检索词').fill('')
  const first=page.waitForRequest(r=>new URL(r.url()).pathname==='/assistant/mdt',{timeout:120000})
  await button('确认并执行').click()
  assert.ok((await first).postDataJSON().sources.some(s=>s.tool==='measure'))
  const result=page.locator('.case-result')
  await result.first().waitFor({timeout:210000})
  await button('下一步').click()
  await page.getByText('想接着做哪一步？').waitFor()
  await label('助手任务').fill('核对尺寸和单位，结合甲状腺超声指南生成综合报告')
  await label('助手任务').press('Enter')
  await page.getByText(/沿用已完成的影像读数/).waitFor()
  const second=page.waitForRequest(r=>new URL(r.url()).pathname==='/assistant/mdt/supplement')
  await button('确认执行').click()
  const revision=(await second).postDataJSON()
  assert.deepEqual(revision.task.steps,['measurements','search','report'])
  assert.deepEqual(revision.documents,[])
  await result.nth(1).waitFor({timeout:220000})
  assert.match(await result.nth(1).locator('.case-delta').innerText(),/未重新分析影像/)
  assert.equal(calls.filter(p=>p==='/segment').length,1)
  assert.equal(calls.filter(p=>p==='/assistant/mdt').length,1)
  assert.equal(calls.filter(p=>p==='/assistant/mdt/supplement').length,1)
  assert.deepEqual(errors,[])
  console.log(JSON.stringify({versions:2,segment:1,steps:revision.task.steps}))
  await page.close()
}
try {
  for(const folder of folders) await exercise(folder)
} finally {
  await browser.close()
}
