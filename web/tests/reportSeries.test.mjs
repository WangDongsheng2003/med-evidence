import assert from 'node:assert/strict'
import test from 'node:test'
import {caseRoute,propose} from '../src/agentFlow.js'
import {stageMaterial} from '../src/mdt.js'
import {compatibility,possibleMatches,reviewSources} from '../src/imageReview.js'
import {selectionOf,tracksOf,documentOf,wantsDifferences,exampleSeries} from '../src/reportSeries.js'

test('explicit longitudinal text task selects the report tool, preserving MDT and follow-up paths',()=>{
  const batch=exampleSeries.map(text=>documentOf(text,'example'))
  assert.deepEqual(batch.map(d=>d.role),['ultrasound','clinical','ultrasound','pathology','ultrasound'])
  const route=(question,more)=>caseRoute({question,batch,...more})
  assert.equal(route('对比历次报告，生成复诊摘要'),'series')
  assert.equal(route('帮我整理这些报告并绘制趋势图'),'series')
  assert.equal(route('导出检查记录为 PDF'),'series')
  assert.equal(route('整理历次检查',{kind:'document',batch:null}),'series')
  assert.equal(route('综合分析这些资料，核对各科记录并生成报告'),'prepare')
  assert.equal(route('对比历次报告，结合指南分析'),'prepare')
  assert.equal(route('对比历次报告，看看图片',{batch:[...batch,{file:{}}]}),'prepare')
  assert.equal(route('对比历次报告，判断良恶性'),'deny')
  assert.equal(route('历次检查',{active:true,batch:null}),'follow')
  assert.equal(wantsDifferences('只整理复诊资料，不计算差值'),false)
  assert.equal(wantsDifferences('对比历次报告，生成复诊摘要'),true)
})

test('explicit mixed image requests keep consultation, active case and block paths distinct',()=>{
  const batch=[{text:'超声检查'},{file:{name:'image.JPG'}}]
  const run=(question,options)=>caseRoute({question,batch,...options})
  assert.equal(run('关联原图并复核医院报告'),'series')
  assert.equal(run('影像与报告对照'),'series')
  assert.equal(run('综合分析这些资料，核对各科记录并生成报告'),'prepare')
  assert.equal(run('关联原图并复核报告，判断良恶性'),'deny')
  assert.equal(run('关联原图并复核医院报告',{batch:[...batch,{blocks:[{}]}]}),'prepare')
  assert.notEqual(run('关联原图并复核医院报告',{active:true}),'series')
})

test('only independent, concordant, calibrated same-target readings can be compared',()=>{
  const sources=reviewSources([{role:'clinical'},{role:'ultrasound',ref:'R2',kind:'检查',date:'2025-03-01',
    rows:[{key:'R2.1',warnings:[],site:'左叶',dimensions_mm:[2]}]}])
  assert.deepEqual(sources.map(s=>s.key),['R2','R2.1'])
  const link={day:'2025-03-01',side:'左',plane:'横切',points:[{x:3,y:5},{x:10,y:9}]}
  const check=(extra={},scale=[1,1],s=sources[1])=>compatibility(s,{...link,...extra},scale)
  assert.deepEqual(possibleMatches(sources,link),[sources[1]])
  assert.deepEqual(possibleMatches(sources,{...link,side:'右'}),[])
  assert.deepEqual(possibleMatches(sources,{...link,day:''}),[])
  assert.deepEqual(possibleMatches(sources,{...link,side:''}),[sources[0]])
  assert.deepEqual(check(),{conflict:'',reasons:[]})
  for(const c of [{day:''},{side:''},{plane:''},{points:null}]) assert.ok(check(c).reasons.length)
  for(const c of [{day:'2025-03-02'},{side:'右'},{frame:{modality:'CT'}}]) assert.ok(check(c).conflict)
  assert.ok(check({},null).reasons.length)
  assert.ok(check({},[1,1],sources[0]).reasons.length)
})

test('suggestions are editable, unpaired records do not enter a comparison',()=>{
  const groups=[['R1.1','R3.2'],['R1.2','R3.1']]
  const chosen=selectionOf(groups)
  assert.deepEqual(tracksOf(chosen),groups)
  chosen['R1.1']=''
  assert.deepEqual(tracksOf(chosen),[['R3.2'],groups[1]])
})

test('unclassified uploads defer model assignment until a consultation is requested',async t=>{
  const calls=[]
  t.mock.method(globalThis,'fetch',async path=>{
    calls.push(path)
    return Response.json(path==='/reports/import'?{text:'待核摘记'}:{role:'clinical'})
  })
  const signal=new AbortController().signal
  const doc=await stageMaterial(new File(['note'],'note.txt'),signal,{infer:false})
  assert.deepEqual(calls,['/reports/import'])
  const bundle=[doc,{role:'ultrasound',text:'超声报告'}]
  const out=await propose({bundle,signal,question:'会诊'})
  assert.equal(out[0].role,'clinical')
  assert.deepEqual(calls,['/reports/import','/assistant/mdt/assign'])
})
