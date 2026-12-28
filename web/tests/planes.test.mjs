import test from 'node:test'
import assert from 'node:assert/strict'
import {measureRegion,dimensions,planeScale} from '../src/geometry.js'
import {caseRoute} from '../src/agentFlow.js'
import {imageOptions} from '../src/caseExecution.js'
import {editableCase} from '../src/caseMemory.js'

test('单层预览按实际缩放修正行列间距，拒绝缺失或未核实的标定',()=>{
  const row={calibration:'DICOM PixelSpacing',spacing:[.7,.25],width:2400,height:1200}
  const image={width:600,height:300}
  const {scale,calibration}=planeScale(row,image,2)
  assert.deepEqual(scale,[2.8,1])
  assert.match(calibration,/第 3 层/)
  for (const bad of [{spacing:[0,.5]},{spacing:[Infinity,.5]},{calibration:null}])
    assert.deepEqual(planeScale({...row,...bad},image,0),{})
  assert.equal(caseRoute({kind:'study',roi:{},question:'框选分割并测量大小'}),'prepare')
  assert.notDeepEqual(imageOptions({scale},'radiology'),imageOptions({},'radiology'))
})

test('非方形像素按物理坐标测量直径、面积及周长，标定前后长轴方向可以颠倒',()=>{
  const mask=new Uint8Array(100)
  for(let i=3;i<7;i++) mask.fill(255,i*10+2,i*10+8)
  const spacing=[2,.5]
  const g=measureRegion(mask,10,10,{x:0,y:0,w:10,h:10},null,null,false,spacing)
  assert.deepEqual(dimensions(g,spacing),{long:8,short:3,area:24,perimeter:22})
  assert.deepEqual(dimensions(g),{long:6,short:4,area:24,perimeter:20})
  assert.equal(dimensions(g,[null,.5]),null)
})

test('存档恢复时，各科的既往报告与临床检验分开',()=>{
  const prior=editableCase({case:{},roles:[]},{sources:['ultrasound','radiology','clinical'].map(role=>({role,tool:'previous',text:role}))})
  assert.deepEqual(prior.priorReports,{ultrasound:'ultrasound',radiology:'radiology'})
  assert.equal(prior.previousText,'clinical')
})
