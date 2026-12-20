import assert from 'node:assert/strict'
import test from 'node:test'
import { describeRegion, stepsFor, suggestedQuery } from '../src/imageTools.js'
import { measureRegion } from '../src/geometry.js'

test('执行顺序固定，不接受任意工具，不重复分割', () => {
  const tasks = ['search','features','measure','segment','measure']
  assert.deepEqual(stepsFor(tasks, false), ['segment','measure','features','search'])
  assert.deepEqual(stepsFor(tasks, true), ['reuse','measure','features','search'])
  assert.deepEqual(stepsFor(['search'], false), ['search'])
  assert.deepEqual(stepsFor(['features'], true), ['reuse','features'])
  for (const bad of [undefined, 1, 'segment', [], ['other'], ['search','__proto__']])
    assert.deepEqual(stepsFor(bad, false), [])
})

test('实际掩膜的像素、比例换算和亮点筛选状态', () => {
  const pixels = new Uint8Array(64)
  for (let row = 1; row <= 4; row++) pixels.fill(255, row*8+1, row*8+7)
  const data = measureRegion(pixels,8,8,{x:0,y:0,w:8,h:8},null,new Uint8Array(64).fill(38))
  const result = describeRegion(data, null, ['measure','features'], false)
  assert.match(result.measure, /24 px²/)
  assert.doesNotMatch(result.measure, /mm/)
  assert.match(result.features, /38.0，区域过小/)
  const scaled = describeRegion(data, 0.5, ['measure'], true)
  assert.match(scaled.measure, /6.00 mm²/)
  assert.equal(scaled.features, undefined)
  assert.match(scaled.region, /点选区域/)
})

test('缺失或异常区域不生成测量值', () => {
  assert.equal(describeRegion(null,1,['features']), null)
  for (const issue of ['empty','full','missing','failed']) {
    const data = describeRegion({issue}, 1, ['features','measure'])
    assert.ok(data.error && !data.measure && !data.features)
  }
})

test('检索使用相关关键词，不转发整段任务', () => {
  const q = suggestedQuery('样本编号999，查一下亮点的指南依据')
  assert.match(q, /点状强回声/)
  assert.doesNotMatch(q, /999/)
  assert.match(suggestedQuery('查垂直位依据'), /垂直位/)
})
