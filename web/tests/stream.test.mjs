import test from 'node:test'
import assert from 'node:assert/strict'
import { streamQA } from '../src/client.js'

function reply(text) {
  const bytes = new TextEncoder().encode(text)
  return new Response(new ReadableStream({
    start(controller) {
      for (const b of bytes) controller.enqueue(Uint8Array.of(b))
      controller.close()
    },
  }), { headers: { 'Content-Type': 'text/event-stream' } })
}

test('decode split Unicode frames and keep credentials out of JSON', async t => {
  const seen = []
  const key = 'x'.repeat(32)
  t.mock.method(globalThis, 'fetch', async (path, options) => {
    assert.equal(path, '/qa/stream')
    assert.equal(options.redirect, 'error')
    assert.equal(options.headers['X-DeepSeek-Key'], key)
    assert.ok(!options.body.includes(key))
    return reply('event: delta\r\ndata: {"text":"引用"}\r\n\r\nevent: done\ndata: {"answer":"原文"}\n\n')
  })
  const result = await streamQA({provider:'deepseek', confirmation:'approved'}, key, undefined,
    (...item) => seen.push(item))
  assert.deepEqual(seen, [['delta', '引用']])
  assert.equal(result.answer, '原文')
})

test('no key for local mode and no success without a final event', async t => {
  const frames = ['', 'event: error\ndata: {"text":"失败"}\n\n']
  t.mock.method(globalThis, 'fetch', async (_, options) => {
    assert.ok(!('X-DeepSeek-Key' in options.headers))
    return reply(frames.shift())
  })
  for (const message of [/断开/, /失败/])
    await assert.rejects(streamQA({provider:'local'}, 'unused', undefined, () => {}), message)
})
