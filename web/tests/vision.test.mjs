import test from 'node:test'
import assert from 'node:assert/strict'
import { previewSize, packPreview, recentTurns } from '../src/vision.js'

test('预览保留比例，不放大小图，不上传透明度或元数据', () => {
  assert.deepEqual(previewSize(2320,1728),[672,501])
  assert.deepEqual(previewSize(12,8),[12,8])
  assert.deepEqual(previewSize(1,8192),[1,672])
  const mock = {width:2,height:1,getContext:()=>({
    getImageData:()=>({data:new Uint8Array([1,2,3,255,4,5,6,255])})
  })}
  assert.deepEqual(packPreview(mock),{width:2,height:1,rgb:'AQIDBAUG'})
})

test('只携带最近三轮文字，历史不包含图片、片段或文件名', () => {
  const turns = Array.from({length:5},(_,i)=>({question:String(i),answer:'好'.repeat(800),
    hits:['secret'],rgb:'private'}))
  const recent = recentTurns(turns)
  assert.deepEqual(recent.map(t=>t.question),['2','3','4'])
  assert.equal(recent[0].answer.length,500)
  assert.deepEqual(Object.keys(recent[0]),['question','answer'])
})
