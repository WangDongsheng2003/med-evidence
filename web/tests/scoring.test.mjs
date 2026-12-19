import test from 'node:test'
import assert from 'node:assert/strict'
import { baselineChange, counts, coverageCounts, foldedReference, holdoutCounts, partTotals, refusalReason, routeComparison, scoreAnswer, verdict } from '../src/scoring.js'

const docs = { manual: 'hash' }
const row = { relevant: ['manual#2'], phrases: ['required text'] }
const citation = { sha256: 'hash', page: 2, text: 'required\ntext' }

test('holdout groups require complete page excerpts or an explicit refusal', () => {
  const scored = (validation_group, relevant, outcome, matched=[]) => ({
    validation_group, relevant, scores: { BM25: {outcome, coverage:{primary:{matched}}} },
  })
  const pages=['a#1','a#2']
  const sample=[
    scored('multi', pages, 'answered', pages),
    scored('multi', pages, 'answered', ['a#1','a#3']),
    scored('multi', pages, 'false_refusal'),
    scored('unknown', [], 'false_answer'),
    scored('mixed', [], 'correct_refusal'),
    scored('mixed', [], 'error'),
  ]
  assert.deepEqual(holdoutCounts(sample,'BM25','multi'), {passed:1,total:3})
  assert.deepEqual(holdoutCounts(sample,'BM25','mixed'), {passed:1,total:2})
  assert.deepEqual(holdoutCounts(sample,'BM25','unknown'), {passed:0,total:1})
  assert.deepEqual(holdoutCounts(sample,'BM25','single'), {passed:0,total:0})
})

test('extra calls count only after an initial attempt, negative rows stay out of coverage', () => {
  const row = {relevant:['doc#3'], anchors:{'doc#3':'text'},
    baseline:{BM25:{coverage:{primary:{matched:[]}}}},
    scores:{BM25:{coverage:{primary:{matched:['doc#3']}},model_calls:3,lookups:1}}}
  const negative = {relevant:[], scores:{BM25:{model_calls:0,lookups:2}}}
  assert.deepEqual(partTotals([row,negative],'BM25'),
    {total:1,before:0,final:1,calls:3,lookups:3,retries:2})
  assert.equal(scoreAnswer({...row,phrases:[]}, {status:'abstained',reason:'partial_evidence',citations:[]}, docs).outcome,
    'false_refusal')
})

test('route comparison distinguishes correct pages from matching excerpts', () => {
  const found = {matched: ['a#1']}, missed = {matched: []}
  const old = {coverage:{retrieved:missed,primary:missed},full_coverage:true}
  const score = {coverage:{retrieved:found,primary:found},split_only:{matched:[],full_coverage:true},full_coverage:true}
  const sample = {anchors:{'a#1':'value'}, relevant:['a#1'], scores:{BM25:score},baseline:{BM25:old},
    original_ranked:{BM25:['a#1']},ranked:{BM25:['a#1']}}
  assert.deepEqual(routeComparison(sample, 'BM25'),
    {originalHits:false, routedHits:true, before:false, routed:false, final:true})
  delete sample.anchors
  assert.equal(routeComparison(sample, 'BM25').before,true)
})

test('complete questions and individual page excerpts use separate denominators', () => {
  const one = {matched:['a#1']}, both = {matched:['a#1','b#1']}
  const coverage = {retrieved:both, first:one, selected:both, primary:one}
  const sample = {anchors:{'a#1':'one','b#1':'two'}, relevant:both.matched,
    scores:{BM25:{coverage, outcome:'answered',full_coverage:true,all_phrases:true}}}
  const stats = coverageCounts([sample, {scores:{BM25:{}}}], 'BM25')
  assert.deepEqual([stats.total,stats.evidence,stats.primary,stats.hits.primary], [1,2,0,1])
  assert.equal(stats.selected, 1)
  assert.equal(verdict(sample.scores.BM25, sample), '缺原文')
  const swapped = [{sha256:'a',page:1,text:'two'}, {sha256:'b',page:1,text:'one'}]
  assert.equal(verdict(scoreAnswer({...sample, phrases:['one','two']},
    {status:'answered', citations:swapped}, {a:'a',b:'b'})), '缺原文')
})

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
  for (const reason of ['missing_value', 'missing_focus', 'missing_attribute', 'missing_relation']) {
    const result = {status:'abstained', reason, citations:[]}
    assert.ok(refusalReason(reason))
    for (const test of [row, { relevant: [], phrases: [] }]) {
      const score = scoreAnswer(test, result, docs)
      rows.push({ ...test, scores: { BM25: {...score, model_called:reason === 'missing_focus'} } })
    }
  }
  assert.deepEqual(counts(rows, 'BM25'), {
    positives:4, negatives:4, rejected:4, missed:4, errors:0, wrong:0, skipped:6,
  })
})
