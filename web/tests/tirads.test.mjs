import assert from 'node:assert/strict'
import test from 'node:test'
import { countFeatures, example, fields, matchPassage, references } from '../src/tirads.js'

test('普通计数的 64 种组合及分类边界', () => {
  const labels = ['2','3','4A','4B','4C','4C','5']
  const keys = ['solid', 'dark', 'vertical', 'margin', 'micro', 'comet']
  assert.deepEqual(fields.map(([key]) => key), keys)
  for (let bits = 0; bits < 64; bits++) {
    const input = { scope: 'ordinary' }
    keys.forEach((key, i) => { input[key] = bits & (1 << i) ? 'yes' : 'no' })
    const positive = (bits & 31).toString(2).split('1').length - 1
    const expected = positive - ((bits & 48) === 32 ? 1 : 0)
    const result = countFeatures(input)
    assert.equal(result.total, expected)
    assert.equal(result.category, labels[expected + 1])
    assert.equal(result.items.filter(item => item.suppressed).length, (bits & 48) === 48 ? 1 : 0)
  }
})

test('微钙化与彗星尾同时出现时不抵消，边缘组只占一项', () => {
  const result = countFeatures({ ...example, margin: 'yes' })
  assert.deepEqual(result.items.map(item => item.points), [1,0,0,1,1,0])
  assert.equal(result.category, '4C')
  assert.equal(countFeatures({ ...example, micro: 'no' }).total, 0)
})

test('未确认、范围外和无效值均不出分，影像数据不能替代确认', () => {
  for (const scope of [undefined, '', 'outside', 'special', 'other']) {
    assert.equal(countFeatures({ ...example, scope }), null)
  }
  for (const [key] of fields) {
    for (const value of [undefined, '', 'unknown', false, 0]) {
      assert.equal(countFeatures({ ...example, [key]: value, bright_count: 4, height_width_ratio: 2 }), null)
    }
  }
})

test('原文匹配允许换行，不能仅凭页码或单个关键词链接', () => {
  for (const ref of references) {
    const partial = {text: ref.terms[0], evidence_id: 'partial'}
    assert.equal(matchPassage([partial], ref), undefined)
    const full = {text: ref.terms.join(' ').split('').join('\n'), evidence_id: 'full'}
    assert.equal(matchPassage([partial, full], ref), 'full')
  }
})
