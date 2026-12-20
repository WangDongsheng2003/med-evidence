import test from 'node:test'
import assert from 'node:assert/strict'
import { checkFormat, distance, imagePoint, mmPerPixel } from '../src/calipers.js'

test('projection preserves original coordinates across zoom and scroll', () => {
  const a = imagePoint(150, 100, {left: 100, top: 50, width: 400, height: 200}, 800, 400)
  const b = imagePoint(50, 20, {left: -50, top: -80, width: 800, height: 400}, 800, 400)
  assert.deepEqual(a, {x: 100, y: 100})
  assert.deepEqual(a, b)
  assert.equal(distance([a, {x: 103, y: 104}]), 5)
})

test('conversion requires a usable reference and a positive finite length', () => {
  const pair = [{x: 1, y: 1}, {x: 31, y: 41}]
  assert.equal(mmPerPixel(null, '2'), null)
  assert.equal(mmPerPixel([pair[0], pair[0]], '10'), null)
  for (const n of ['', '0', '-1', 'NaN', 'Infinity']) assert.equal(mmPerPixel(pair, n), null)
  assert.equal(mmPerPixel(pair, '10'), 0.2)
})

test('file selection checks image signatures and size before decoding', async () => {
  await checkFormat(new Blob([Uint8Array.of(137,80,78,71,13,10,26,10)]))
  await checkFormat(new Blob([Uint8Array.of(255,216,255,224,0,1,2,3)]))
  await assert.rejects(checkFormat(new Blob(['bad'], { type: 'image/png' })), /PNG/)
  await assert.rejects(checkFormat({size: 16 * 1024 * 1024 + 1}), /16 MiB/)
})
