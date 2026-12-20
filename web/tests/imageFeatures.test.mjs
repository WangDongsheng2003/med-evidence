import test from 'node:test'
import assert from 'node:assert/strict'
import { measureRegion } from '../src/geometry.js'
import { grayscale } from '../src/imageFeatures.js'

function fixture(w = 40, h = 40) {
  const mask = new Uint8Array(w*h), gray = new Uint8Array(w*h).fill(10)
  function fill(x, y, width, height, level, value = 255) {
    for (let row = y; row < y + height; row++) {
      const i = row * w + x
      gray.fill(level,i,i+width)
      mask.fill(value,i,i+width)
    }
  }
  const measure = (anchor = null, region = {x:0,y:0,w,h}) => measureRegion(mask,w,h,region,anchor,gray)
  return {fill, measure, mask, gray}
}

test('original RGBA converts to grayscale with black compositing', () => {
  const rgba = Uint8Array.of(255,0,0,255, 0,255,0,255, 0,0,255,255, 220,220,220,0, 255,255,255,128)
  assert.deepEqual([...grayscale(rgba)], [76,150,29,0,128])
})

test('a horizontal rectangle distinguishes screen height/width from principal chords', () => {
  const f = fixture()
  f.fill(5,5,20,10,60)
  const {ratio, features:r} = f.measure()
  assert.equal(ratio, 2)
  assert.equal(r.height_width_ratio, 0.5)
  assert.equal(r.solidity, 1)
  assert.deepEqual(r.edge, {samples:60,mean_abs_difference:50})
  assert.equal(r.gray.mean, 60)
  assert.equal(r.gray.sd, 0)
  assert.equal(r.gray.histogram[7], 200)
  assert.equal(r.bright.count, 0)
})

test('selected island only, two central values in the median and grayscale statistics', () => {
  const f = fixture()
  f.fill(4,4,16,12,44)
  f.fill(25,5,5,10,50)
  f.fill(30,5,5,10,101)
  const r = f.measure({x:27,y:7}).features
  assert.equal(r.gray.mean, 75.5)
  assert.equal(r.gray.median, 75.5)
  assert.equal(r.gray.sd, 25.5)
  assert.equal(r.gray.histogram.reduce((a,b)=>a+b), 100)
  assert.equal(f.measure().features.gray.mean, 44)
  assert.equal(f.measure({x:0,y:0}).issue,'missing')
})

test('convex hull uses pixel corners, holes and notches reduce solidity', () => {
  const f = fixture()
  f.fill(5,5,10,10,30)
  f.fill(8,8,5,2,10,0)
  assert.equal(f.measure().features.solidity,0.9)
  f.fill(5,5,10,10,30)
  f.fill(10,10,5,5,10,0)
  assert.equal(f.measure().features.solidity,75/87.5)
})

test('clipped boundaries do not sample outside the ROI or across another component', () => {
  const f = fixture()
  f.fill(10,10,10,10,50)
  f.fill(21,10,1,10,230)
  const r=f.measure(null,{x:10,y:10,w:14,h:14})
  assert.equal(r.features.edge.samples,10)
  assert.equal(r.features.edge.mean_abs_difference,40)
  f.fill(0,0,40,40,10,0)
  f.fill(2,2,1,1,255)
  const tiny=f.measure().features
  assert.equal(tiny.edge.mean_abs_difference,null)
  assert.equal(tiny.bright,null)
})

test('brightness filters isolated, boundary and oversized groups, keeps diagonal connectivity', () => {
  const f = fixture(100,100)
  f.fill(5,5,90,90,30)
  f.fill(5,6,3,3,250)
  f.fill(15,15,1,1,255)
  f.fill(40,20,11,10,220)
  for (let i=0;i<3;i++) f.fill(20+i,20+i,1,1,200)
  const before=f.mask.slice()
  const b=f.measure().features.bright
  assert.equal(b.count,1)
  assert.equal(b.threshold,180)
  assert.deepEqual(b.points,[{x:21.5,y:21.5,area_px:3,peak:200}])
  assert.deepEqual(f.mask,before)
})

test('peak ordering and display cap preserve the full candidate count', () => {
  const f=fixture(110,110)
  f.fill(5,5,100,100,20)
  for(let i=0;i<25;i++) f.fill(10+i%5*10,10+Math.floor(i/5)*10,2,2,200+i)
  const b=f.measure().features.bright
  assert.equal(b.count,25)
  assert.equal(b.points.length,20)
  assert.equal(b.points[0].peak,224)
  assert.equal(b.points.at(-1).peak,205)
})
