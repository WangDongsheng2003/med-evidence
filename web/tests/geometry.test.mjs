import test from 'node:test'
import assert from 'node:assert/strict'
import { dimensions, measureRegion } from '../src/geometry.js'

const width = 100, height = 80
const frame = {x:0, y:0, w:width, h:height}
function mask(inside) {
  return Uint8Array.from({length:width * height}, (_, i) =>
    inside(i % width, Math.floor(i / width)) ? 255 : 0)
}
const measure = (pixels, anchor = null) => measureRegion(pixels,width,height,frame,anchor)

test('MDT ranks the five largest components and preserves independent gray values',()=>{
  const pixels=mask((x,y)=>x<66 && x%10<5 && y<4+Math.floor(x/10))
  const gray=Uint8Array.from(pixels,(_,i)=>Math.floor((i%width)/10)*20)
  const result=measureRegion(pixels,width,height,frame,null,gray,true)
  assert.equal(result.components,7)
  assert.deepEqual(result.regions.map(r=>r.area),[50,45,40,35,30])
  assert.deepEqual(result.regions.map(r=>r.features.gray.mean),[120,100,80,60,40])
  assert.equal(measureRegion(mask((x,y)=>x<3&&y<3),width,height,frame,null,null,true).issue,'tiny')
  assert.equal(measure(pixels).area,50)
})
const rectangle = mask((x,y) => 10 <= x && x < 30 && 20 <= y && y < 30)

test('rectangle spans complete pixel cells, with independent calibration for area', () => {
  const r = measure(rectangle)
  assert.deepEqual(dimensions(r), {long:20,short:10,area:200,perimeter:60})
  assert.equal(r.ratio,2)
  assert.equal(r.circularity,4*Math.PI*200/3600)
  assert.deepEqual(r.center,{x:20,y:25})
  assert.deepEqual(r.lines[0].a,{x:10,y:25})
  assert.deepEqual(r.lines[0].b,{x:30,y:25})
  assert.deepEqual(dimensions(r,0.5),{long:10,short:5,area:50,perimeter:30})
  for (const scale of [null, 0, -1, NaN, Infinity, Number.MAX_VALUE]) assert.equal(dimensions(r,scale),null)
  assert.equal(r.touchesEdge,false)
  assert.equal(rectangle[20*width+10],255)
})

test('tilted ellipse uses perpendicular directions through its centre', () => {
  const angle = Math.PI / 5, c = Math.cos(angle), s = Math.sin(angle)
  const r = measure(mask((x,y) => {
    const dx=x-50, dy=y-40
    return ((dx*c+dy*s)/31)**2 + ((-dx*s+dy*c)/13)**2 <= 1
  }))
  const [a,b] = r.lines
  assert.ok(Math.abs(a.length-62)<1.5 && Math.abs(b.length-26)<1.5)
  const dot = (a.b.x-a.a.x)*(b.b.x-b.a.x)+(a.b.y-a.a.y)*(b.b.y-b.a.y)
  assert.ok(Math.abs(dot)<1e-8)
  assert.ok(Math.abs((a.b.x-a.a.x)/a.length-c)<0.02)
})

test('separate islands, diagonal contact and row wrap never merge', () => {
  const pixels = mask((x,y) => (x<3 && y<3) || (x===3 && y===3) || (x===99 && y===0))
  const r = measure(pixels)
  assert.equal(r.components,3)
  assert.equal(r.total,11)
  assert.equal(r.area,9)
  assert.equal(r.touchesEdge,true)
  assert.equal(r.perimeter,12)
  const tiny = measure(pixels,{x:3.5,y:3.5})
  assert.equal(tiny.area,1)
  assert.equal(tiny.lines,null)
  assert.equal(measure(pixels,{x:5,y:2}).issue,'missing')
})

test('a central hole has a perimeter but no foreground chord through its centre', () => {
  const r = measure(mask((x,y) => x<10 && y<10 && !(x>=3 && x<7 && y>=3 && y<7)))
  assert.equal(r.area,84)
  assert.equal(r.perimeter,56)
  assert.equal(r.lines,null)
  assert.equal(r.ratio,null)
  assert.equal(dimensions(r).long,null)
})

test('reject empty and all-foreground masks, clip to a partial ROI', () => {
  assert.equal(measure(mask(()=>false)).issue,'empty')
  assert.equal(measure(mask(()=>true)).issue,'full')
  const r=measureRegion(rectangle,width,height,{x:20,y:10,w:20,h:30})
  assert.equal(r.touchesEdge,true)
  assert.deepEqual(r.bounds,{left:20,top:20,right:30,bottom:30})
  assert.equal(r.area,100)
})
