import test from 'node:test'
import assert from 'node:assert/strict'
import { thumbnail } from '../src/thumbnail.js'

test('bilinear grayscale sampling at pixel centres', () => {
  const rgba = new Uint8ClampedArray([
    255,0,0,255, 0,255,0,255,
    0,0,255,255, 255,255,255,0,
  ])
  assert.deepEqual([...thumbnail(rgba, 2, 2, 2)], [76,150,29,0])
  assert.deepEqual([...thumbnail(rgba, 2, 2, 1)], [64])
})

test('a narrow source expands without wrapping or cropping', () => {
  const gray = [0,0,0,255, 255,255,255,255]
  const resized = thumbnail(gray, 1, 2, 4)
  assert.deepEqual([resized[0],resized[5],resized[10],resized[15]], [0,64,191,255])
})
