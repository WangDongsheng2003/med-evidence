import test from 'node:test'
import assert from 'node:assert/strict'
import { baselineChange, counts, foldedReference, refusalReason, scoreAnswer, verdict } from '../src/scoring.js'

const docs = { manual: 'hash' }
const row = { relevant: ['manual#2'], phrases: ['required text'] }
const citation = { sha256: 'hash', page: 2, text: 'required\ntext' }

test('flag folded reference pages by filename and page, including aliases', () => {
  const sample = { ...row, scores: {BM25: {}, RRF: {supplementary: []}} }
  assert.equal(foldedReference(sample), false)
  sample.scores.RRF.supplementary.push({sources: ['other'], page: 2})
  assert.equal(foldedReference(sample), false)
  sample.scores.RRF.supplementary.push({sources: ['file', 'manual'], page: 2})
  assert.equal(foldedReference(sample), true)
})

test('an error can disappear and still result in a new false answer', () => {
  const pair = (before, after) => ({
    baseline: {BM25: {outcome: before}}, scores: {BM25: {outcome: after}},
  })
  assert.ok(refusalReason('output_limit'))
  assert.deepEqual(baselineChange([
    pair('error', 'false_answer'), pair('error', 'error'), pair('false_answer', 'false_answer'),
  ], 'BM25'), {errors: 2, resolved: 1, newWrong: 1})
})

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

test('support checks count as refusals, skipped calls are counted separately', () => {
  const rows = []
  for (const reason of ['missing_value', 'missing_focus']) {
    const result = {status:'abstained', reason, citations:[]}
    assert.ok(refusalReason(reason))
    for (const test of [row, { relevant: [], phrases: [] }]) {
      const score = scoreAnswer(test, result, docs)
      rows.push({ ...test, scores: { BM25: {...score, model_called:reason === 'missing_focus'} } })
    }
  }
  assert.deepEqual(counts(rows, 'BM25'), {
    positives:2, negatives:2, rejected:2, missed:2, errors:0, wrong:0, skipped:2,
  })
})
