import assert from 'node:assert/strict'
import test from 'node:test'
import {readTool,request} from '../src/client.js'
import {executePlan} from '../src/assistantPlan.js'

test('local lookup can retry a transient failure once without changing scope',async t=>{
  const calls=[]
  t.mock.method(globalThis,'fetch',async(path,opts)=>{
    calls.push([path,opts.body])
    return Response.json({}, {status:503})
  })
  const signal=new AbortController().signal
  await assert.rejects(readTool('/search',{question:'模拟检索',collection:'示例'},signal),{status:503})
  assert.equal(calls.length,2)
  assert.deepEqual(calls[0],calls[1])
  await assert.rejects(readTool('/assistant/chat',{},signal),/仅允许/)
  await assert.rejects(readTool('/assistant/mdt',{},signal),/仅允许/)
  assert.equal(calls.length,2)
})

test('invalid input, unreadable output and cancelled requests are never retried',async t=>{
  const ctl=new AbortController()
  let calls=0
  t.mock.method(globalThis,'fetch',async()=>{
    calls++
    if (calls===1) return Response.json({},{status:422})
    if (calls===2) return new Response('not a response object')
    return Response.json({},{status:503})
  })
  await assert.rejects(readTool('/reports/import',new FormData(),ctl.signal),{status:422})
  await assert.rejects(readTool('/search',{},ctl.signal),/有效结果/)
  await assert.rejects(readTool('/search',{},ctl.signal,()=>ctl.abort()),{name:'AbortError'})
  assert.equal(calls,3)
})

test('deadline covers the response body and does not replay an active request',async t=>{
  const timer=new AbortController()
  t.mock.method(AbortSignal,'timeout',()=>timer.signal)
  const fetch=t.mock.method(globalThis,'fetch',async()=>({
    ok:true, json:async()=>{timer.abort();return {hits:[1]}}
  }))
  await assert.rejects(readTool('/search',{},new AbortController().signal),{timedOut:true})
  assert.equal(fetch.mock.callCount(),1)
})

test('invalid image output is distinguished from a service outage',async t=>{
  t.mock.method(globalThis,'fetch',async()=>Response.json({detail:'结果无效'},
    {headers:{'X-Model-Failure':'response'},status:503}))
  await assert.rejects(request('/vision/ask',{},'POST',new AbortController().signal),{invalidOutput:true})
})

test('a failed planner is bypassed for remaining approved tools in this branch',async()=>{
  let attempts=0
  const calls=[]
  const result=await executePlan({kind:'report',question:'核对报告',steps:['read','search','passages','report'],
    signal:new AbortController().signal,update(){},
    decide:async()=>{attempts++; throw new Error('offline')},
    run:async id=>{calls.push(id);return id==='read'?undefined:{hits:[1]}}})
  assert.equal(attempts,1)
  assert.deepEqual(calls,['read','search'])
  assert.match(result.errors.read,/有效结果/)
  assert.match(result.errors.report,/前置步骤/)
  assert.match(result.errors.passages,/前置步骤/)
})
