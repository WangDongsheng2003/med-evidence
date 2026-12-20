import test from 'node:test'
import assert from 'node:assert/strict'
import { inflateSync } from 'node:zlib'
import { fit, thumbnail } from '../src/thumbnail.js'
import { selection, restore, applyStrokes, encodeMask } from '../src/maskEdit.js'

test('reverse drag uses original pixel coordinates', () => {
  assert.deepEqual(selection({x:9.1,y:6},{x:2.7,y:2}), {x:3,y:2,w:6,h:4})
})

test('landscape and portrait padding are removed before restoring an offset region', () => {
  for (const [w,h] of [[5,2],[2,5],[5,5]]) {
    const box = fit(w,h,5,true)
    const roi = {x:1,y:2,w,h}
    const pixels = thumbnail(new Uint8Array(w*h*4).fill(255),w,h,5,true)
    assert.equal(pixels.filter(Boolean).length,w*h)
    assert.equal(pixels[box.top*5+box.left],255)
    const scores = new Float32Array(25).fill(1)
    for(let i=0;i<h;i++) scores.fill(0,(i+box.top)*5+box.left,(i+box.top)*5+box.left+w)
    scores[(box.top+h-1)*5+box.left] = 0.5
    const mask = restore(scores,box,roi,9,9,0.5)
    assert.equal(mask.filter(Boolean).length,1)
    assert.equal(mask[(roi.y+h-1)*9+1],255)
    assert.equal(restore(scores,box,roi,9,9,0.51).some(Boolean),false)
  }
})

test('direct resize repeats labels at pixel centres', () => {
  const roi = {x:0,y:0,w:4,h:2}
  const mask = restore([0,1,1,0],fit(4,2,2,false),roi,4,2,0.5)
  assert.deepEqual([...mask],[0,0,255,255,255,255,0,0])
})

test('rapid strokes are connected and clipped, with undo independent of threshold', () => {
  const roi = {x:2,y:1,w:14,h:4}
  const empty = new Uint8Array(100)
  const paint = {points:[{x:0,y:2.5},{x:19,y:2.5}],radius:1,value:255}
  const erase = {points:[{x:9.5,y:2.5}],radius:1,value:0}
  const painted = applyStrokes(empty,20,roi,[paint])
  assert.ok(painted.subarray(42,56).every(n=>n===255))
  assert.ok(!painted[41] && !painted[56])
  assert.equal(applyStrokes(empty,20,roi,[paint,erase])[49],0)
  assert.equal(applyStrokes(empty,20,roi,[paint])[49],255)
  assert.equal(empty.some(Boolean),false)
  assert.equal(applyStrokes(empty.slice().fill(255),20,roi,[erase])[49],0)
})

test('export is single channel 8-bit PNG with lossless rows', async () => {
  const file = await encodeMask(Uint8Array.of(255,0,0,0,255,255),3,2)
  const bytes = Buffer.from(await file.arrayBuffer())
  assert.equal(bytes.readUInt32BE(16),3)
  assert.equal(bytes.readUInt32BE(20),2)
  assert.deepEqual([...bytes.subarray(24,26)],[8,0])
  assert.deepEqual([...inflateSync(bytes.subarray(41,41+bytes.readUInt32BE(33)))],[0,255,0,0,0,0,255,255])
})
