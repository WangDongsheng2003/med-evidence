import assert from 'node:assert/strict'
import test from 'node:test'
import { inputError, measurementForm, historyTurn, request } from '../src/client.js'

const fields = { height: '32', width: '32', row_mm: '', col_mm: '' }

test('missing spacing is omitted, never replaced by zero', () => {
  const file = new File(['demo'], 'test.png')
  const form = measurementForm(file, fields, false)
  assert.equal(form.has('row_mm'), false)
  assert.equal(form.has('col_mm'), false)
  assert.equal(form.get('explain'), 'false')
  assert.equal(form.get('mask').name, 'test.png')
  assert.equal(inputError(fields), '')
})

test('geometry must be integral and spacing must be positive and paired', () => {
  for (const invalid of [
    { height: '0' },
    { width: '0.5' },
    { row_mm: '1' },
    { row_mm: '0', col_mm: '1' },
    { row_mm: '1', col_mm: 'NaN' },
  ]) {
    assert.ok(inputError({ ...fields, ...invalid }))
  }
  assert.equal(inputError({ ...fields, row_mm: '0.2', col_mm: '0.5' }), '')
})

test('restored citations keep the original source IDs', () => {
  const turn = historyTurn({ evidence_ids: ['b', 'a'], citation_ids: [3, 1] })
  assert.deepEqual(turn.citations, [
    { id: 3, evidence_id: 'b' },
    { id: 1, evidence_id: 'a' },
  ])
})

test('retain successful measurement if explanation times out', async (t) => {
  const partial = { status: 'failed', reason: 'model_timeout', measurement: { area_mm2: 25 } }
  t.mock.method(globalThis, 'fetch', async () => Response.json(partial, { status: 504 }))
  assert.deepEqual(await request('/measure', new FormData()), partial)
})

test('model busy displays the API message', async (t) => {
  t.mock.method(globalThis, 'fetch', async () =>
    Response.json({ detail: '请稍后重试' }, { status: 429 }),
  )
  await assert.rejects(request('/agent', { question: 'demo' }), /请稍后重试/)
})
