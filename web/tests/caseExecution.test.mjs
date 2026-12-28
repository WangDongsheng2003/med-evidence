import test from 'node:test'
import assert from 'node:assert/strict'
import {caseToolsFor,imageOptions,duration} from '../src/caseExecution.js'
import {prepareCase} from '../src/mdt.js'

test('the same file and parameters share one in-flight call, then reuse a completed result',async()=>{
  const controller=new AbortController()
  const owner={},file={},events=[]
  const call=caseToolsFor(owner,controller.signal,e=>events.push(e))
  const run=()=>call(file,'测量',['A'],async()=>++count)
  let count=0
  assert.deepEqual(await Promise.all([run(),run()]),[1,1])
  assert.equal(await run(),1)
  assert.deepEqual(events.map(e=>e.state),['完成','合并请求','复用'])
  assert.ok(events.every(e=>Number.isFinite(e.ms) && e.ms>=0))
  assert.equal(await call(file,'测量',['B'],async()=>++count),2)
  assert.equal(await call({},'测量',['A'],async()=>++count),3)
  const other=caseToolsFor({},controller.signal)
  assert.equal(await other(file,'测量',['A'],async()=>++count),4)
  const refresh=caseToolsFor(owner,controller.signal,undefined,true)
  assert.equal(await refresh(file,'测量',['A'],async()=>++count),5)
})

test('different crops, roles, failed tasks and cancelled runs cannot reuse stale outputs',async()=>{
  const owner={},file={},ctrl=new AbortController()
  const call=caseToolsFor(owner,ctrl.signal)
  const photo={region:{x:10,y:0,w:40,h:40}}
  const first=imageOptions(photo,'ultrasound')
  assert.notDeepEqual(first,imageOptions(photo,'radiology'))
  photo.region.x=9
  assert.notDeepEqual(first,imageOptions(photo,'ultrasound'))
  await assert.rejects(call(file,'读取',[],()=>{throw Error('unavailable')}))
  await assert.rejects(call(file,'读取',[],()=>{ctrl.abort();return 'cancelled'}))
  const retry=caseToolsFor(owner,new AbortController().signal)
  assert.equal(await retry(file,'读取',[],async()=>'new'),'new')
  assert.equal(duration(1600),'1.60 秒')
})

test('revised case reads the exact same document once and refreshes deliberately',async t=>{
  const file=new Blob(['合成文字'],{type:'text/plain'})
  file.name='synthetic.txt'
  const config={team:['clinical','qc'],question:'核对日期',notes:{},files:{clinical:file}}
  let calls=0
  const original=globalThis.fetch
  t.after(()=>{globalThis.fetch=original})
  globalThis.fetch=async()=>Response.json({text:'记录 '+(++calls)})
  const cache={}
  const prepare=()=>prepareCase(config,null,'none',cache,new AbortController().signal,()=>{})
  assert.equal((await prepare()).sources[0].text,'记录 1')
  assert.equal((await prepare()).sources[0].text,'记录 1')
  config.question='重新读取'
  assert.equal((await prepare()).sources[0].text,'记录 2')
})
