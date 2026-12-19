import test from 'node:test'
import assert from 'node:assert/strict'
import { scoreAnswer, verdict } from '../src/scoring.js'

const docs = { manual: 'hash' }
const row = { relevant: ['manual#2'], phrases: ['required text'] }
const citation = { sha256: 'hash', page: 2, text: 'required\ntext' }

test('score page and phrase coverage separately', () => {
  const score = (...citations) => verdict(scoreAnswer(row, { status: 'answered', citations }, docs))
  assert.equal(score(citation, citation), '完全匹配')
  assert.equal(score({ ...citation, text: 'other' }), '缺短语')
  assert.equal(score({ ...citation, page: 3 }), '页未齐')
  assert.equal(score(citation, { ...citation, page: 3 }), '含额外页')
})

test('errors cannot count as refusals', () => {
  const check = (status, reason) => verdict(scoreAnswer(
    { relevant: [], phrases: [] }, { status, reason, citations: [] }, docs))
  assert.equal(check('abstained', 'no_hits'), '正确拒答')
  assert.equal(check('abstained', 'invalid_citation'), '执行异常')
  assert.equal(check('answered'), '误答')
})
