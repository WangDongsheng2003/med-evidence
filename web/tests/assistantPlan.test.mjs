import test from 'node:test'
import assert from 'node:assert/strict'
import { answerText, orderSteps, planTask, executePlan, findPassages } from '../src/assistantPlan.js'

test('general tools work without an image or a specialty', () => {
  assert.deepEqual(planTask('none','如何记录像素间距？'),['answer'])
  assert.deepEqual(planTask('none','检索指南'),['search'])
  assert.deepEqual(planTask('image','描述这张图'),['vision'])
  assert.deepEqual(planTask('image','帮我分割目标'),['box'])
  assert.deepEqual(planTask('thyroid','框选分割'),['box'])
  assert.deepEqual(planTask('thyroid','自动分割'),['segment'])
  assert.deepEqual(planTask('image','不要框选分割，只查指南'),['search'])
  assert.throws(()=>planTask('image','不要框选分割'),/未安排/)
  assert.throws(()=>planTask('study','框选分割'),/选择单层并框选目标/)
  assert.deepEqual(planTask('image','框选分割并测量大小'),['box','box_measure'])
  assert.deepEqual(planTask('thyroid','框选分割并测量大小'),['box','box_measure'])
  assert.deepEqual(planTask('image','不要再分割，只量一下大小',{box:{}}),['box','box_measure'])
  assert.deepEqual(planTask('image','分割但不要测量大小'),['box'])
  assert.deepEqual(planTask('thyroid','测量大小',{box:{}}),['box','box_measure'])
  assert.throws(()=>planTask('thyroid','测量框选结果'),/尚无/)
  assert.deepEqual(planTask('thyroid','框选分割并生成报告'),['box','box_measure','box_draft'])
  assert.deepEqual(planTask('image','帮我测量并生成观察草稿',{roi:{}}),['box','box_measure','box_draft'])
  assert.deepEqual(planTask('image','复用掩膜，生成草稿，不要检索',{box:{}}),['box','box_measure','box_draft'])
  assert.throws(()=>planTask('image','不要分割，生成草稿',{roi:{}}),/排除分割/)
  assert.throws(()=>planTask('image','不要测量，生成观察草稿',{roi:{}}),/排除测量/)
  assert.throws(()=>orderSteps('thyroid',['segment','box_draft']),/一种分割/)
  assert.deepEqual(planTask('image','框选分割并测量，不要生成观察草稿'),['box','box_measure'])
  assert.deepEqual(planTask('image','只查指南'),['search'])
  assert.throws(() => planTask('image','测量大小'),/通用看图/)
  assert.throws(() => planTask('none','分析这张图'),/添加/)
  assert.throws(() => planTask('image','判断良恶性'),/观察/)
})

test('tools have fixed prerequisites and no implicit cross-specialty access', () => {
  assert.deepEqual(orderSteps('thyroid',['measure','segment','measure']),['segment','measure'])
  for (const id of ['constructor','__proto__','segment','report','run']) {
    assert.throws(() => orderSteps('image',[id]))
  }
  assert.throws(() => planTask('thyroid','测量',{},{tools:['run']}))
  assert.deepEqual(planTask('thyroid','分割并测量大小，查找相关指南，描述图片'),['segment','measure','search','vision'])
  assert.deepEqual(planTask('thyroid','帮助勾画',{},{tools:['segment']}),['segment'])
  assert.deepEqual(planTask('thyroid','测量，不要查文献',{},{tools:['measure','search']}),['segment','measure'])
  assert.throws(() => planTask('thyroid','不要分割，只测量大小'),/掩膜/)
  assert.deepEqual(planTask('thyroid','不要分割，只测量大小',{segment:{}}),['segment','measure'])
})

test('short documents return original lines and report parsing needs an explicit report type', () => {
  assert.deepEqual(planTask('document','只查找附件中的原句'),['read','passages'])
  assert.deepEqual(planTask('document','定位测量原句'),['read','passages'])
  assert.deepEqual(planTask('report','提取尺寸，检索指南'),['read','report','search'])
  assert.throws(() => planTask('document','提取结节'),/类型/)
  assert.throws(() => planTask('report','两份报告对比'),/人工/)
  const top = findPassages('摘要\n按图核对测量单位。\n结果','测量单位')[0]
  assert.equal(top.quote,'按图核对测量单位。')
  assert.equal(top.line,2)
  assert.deepEqual(findPassages('文字','无匹配'),[])
})

test('flag bibliography fragments while retaining the original excerpt', () => {
  const entry = '[1] １６] ＳｍｉｔｈＡ，示例'
  assert.match(answerText(entry), /疑似混入参考文献/)
  assert.ok(answerText(entry).endsWith(entry))
  assert.equal(answerText('[1] 记录面积。'),'[1] 记录面积。')
})

test('failure skips dependents, keeps independent search and reuses it on retry',async () => {
  const calls = []
  const args = {kind:'thyroid',steps:['measure','search'],signal:new AbortController().signal,
    run:async id => {calls.push(id); if(calls.length===1) throw Error('offline'); return id},
    update:() => {}}
  const first = await executePlan(args)
  assert.deepEqual(Object.keys(first.errors),['segment','measure'])
  const second = await executePlan({...args,previous:first.values})
  assert.deepEqual(calls,['segment','search','segment','measure'])
  assert.deepEqual(second.errors,{})
  assert.equal(second.values.search,'search')
})

test('one eligible tool skips model scheduling and duplicate steps execute only once',async()=>{
  let decisions=0
  const calls=[]
  await executePlan({kind:'thyroid',steps:['measure','measure','segment'],
    signal:new AbortController().signal,update:()=>{},
    decide:async()=>{decisions++},
    run:async id=>{calls.push(id);return {message:id}}})
  assert.equal(decisions,0)
  assert.deepEqual(calls,['segment','measure'])
})

test('cancelling a pending step discards late results and prevents subsequent calls',async () => {
  const ctl = new AbortController()
  const updates = []
  await assert.rejects(executePlan({kind:'thyroid',steps:['measure','search'],signal:ctl.signal,
    run:async () => {ctl.abort(); return 'late'},update:(id,state) => updates.push([id,state])}),
  {name:'AbortError'})
  assert.deepEqual(updates,[['segment','执行中']])
})

test('report depends on measurements and re-plans a single empty search before drafting',async () => {
  const steps = planTask('thyroid','查找指南并生成观察草稿')
  assert.deepEqual(steps,['search','segment','measure','draft'])
  const order = []
  await executePlan({kind:'thyroid',steps,signal:new AbortController().signal,update:()=>{},
    decide:async () => ({action:'call',name:'draft'}),
    run:async id => {
      order.push(id)
      return id==='search' || id==='refine' ? {hits:[]} : {message:'ok'}
    }})
  assert.deepEqual(order,['search','refine','segment','measure','draft'])
  assert.throws(()=>planTask('image','帮我生成报告'),/甲状腺/)
  assert.throws(()=>planTask('thyroid','不要分割，生成草稿'),/掩膜/)
})
