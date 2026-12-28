import assert from 'node:assert/strict'
import test from 'node:test'
import {collaborate,isJoint} from '../src/collaboration.js'
import {planTask} from '../src/assistantPlan.js'

const hit = {page:2,snippet:'测量长径和短径',evidence_id:'sample',sources:['private.pdf']}
const facts = {measurement:{unit:'px'},components:2,touches_edge:true}
const result = {state:'reviewed',finding:0,reference:0,applicability:'related',relevance:'relevant'}
const question = '测量大小，查找相关指南并生成观察草稿'
function fixture() {
  const calls = [], updates = [], controller = new AbortController()
  const actions = {
    segment:()=>({pixels:'private'}),
    measure:()=>({facts,message:'范围\n面积 18 px²\n灰度\n未标定'}),
    search:()=>({hits:[hit]}),
    draft:({search})=>({refs:search.hits.map(h=>({id:h.evidence_id})),message:'草稿'}),
  }
  const opts = {kind:'thyroid',question,steps:planTask('thyroid',question),signal:controller.signal,
    update:(id,state)=>updates.push([id,state]),run:(id,args)=>{
      calls.push(id)
      return actions[id](args)
    }}
  return {opts,actions,calls,updates,controller}
}
const noop = ()=>{}

test('框选测量只提供文字给复核，草稿只能附上复核通过且成功回读的原文',async()=>{
  for (const state of ['match','weak','changed','offline','failed']) {
    const {opts,calls,actions}=fixture()
    opts.kind='image'
    opts.question='框选分割并测量、查找相关指南，生成观察草稿'
    opts.steps=planTask('image',opts.question)
    actions.box=()=>({mask:'secret-mask',overlay:'secret-overlay'})
    actions.box_measure=({box})=>{
      if (state==='failed') throw Error('无法测量')
      assert.equal(box.mask,'secret-mask')
      return {facts,message:'面积 18 px²\n灰度 50',lines:'private-coordinates'}
    }
    actions.box_draft=({box_measure,search,reviewed})=>{
      assert.equal(box_measure.facts,facts)
      assert.ok(reviewed)
      assert.equal(search.hits.length,Number(['match','changed'].includes(state)))
      return {message:'草稿',refs:state==='match'?[{id:hit.evidence_id}]:[]}
    }
    const outcome=await collaborate(opts,async body=>{
      calls.push('review')
      assert.doesNotMatch(JSON.stringify(body),/private|secret/)
      assert.equal(body.findings[0].tool,'box_measure')
      assert.equal(body.findings.length,1)
      assert.match(body.findings[0].text,/面积 18 px²/)
      assert.doesNotMatch(body.findings[0].text,/灰度/)
      if (state==='offline') throw Error('offline')
      return state==='weak'?{...result,relevance:'weak'}:result
    },noop)
    if (state==='failed') {
      assert.ok(!calls.includes('review') && !calls.includes('box_draft'))
      assert.match(outcome.errors.box_draft,/测量/)
    } else {
      assert.deepEqual(calls,['box','search','box_measure','review','box_draft'])
      assert.equal(outcome.values.box_draft.refs.length,Number(state==='match'))
      if (state==='changed') assert.match(outcome.values.box_draft.message,/回读失败/)
    }
  }
})

test('仅组合请求启动协作，尊重只检索、不查文献和附件类型',()=>{
  assert.ok(isJoint('report',planTask('report','核对报告并查找相关指南')))
  assert.ok(isJoint('document',planTask('document','协作复核文中测量原句')))
  assert.ok(isJoint('image',planTask('image','联合复核')))
  assert.equal(isJoint('thyroid',planTask('thyroid','只检索文献')),false)
  assert.equal(isJoint('thyroid',planTask('thyroid','测量大小，不要检索')),false)
  assert.equal(isJoint('none',['answer']),false)
})

test('独立并发，复核后生成草稿，工具输入互相隔离',async()=>{
  const {actions,opts,calls} = fixture()
  let done
  actions.segment = () => new Promise(resolve=>{done=resolve})
  actions.search = args => {
    assert.deepEqual(args,{})
    return {hits:[hit]}
  }
  const pending = collaborate(opts,async body=>{
    assert.ok(!JSON.stringify(body).includes('private'))
    assert.deepEqual(body.findings.map(f=>f.tool),['measure','measure'])
    calls.push('review')
    return result
  },noop)
  assert.deepEqual(calls,['segment','search'])
  done({pixels:'private'})
  const {values,trace} = await pending
  assert.deepEqual(calls,['segment','search','measure','review','draft'])
  assert.match(values.draft.message,/未标定/)
  assert.match(values.draft.message,/触边/)
  assert.equal(values.draft.refs.length,1)
  assert.match(trace.at(-1),/文献复核/)
})

test('分歧、失效、越界和模型离线均不向草稿传递引用',async()=>{
  for(const review of [async()=>({...result,relevance:'weak'}),async()=>({...result,reference:99}),
    async()=>({state:'stale'}),async()=>{throw new Error('offline')}]){
    const {opts}=fixture()
    const {values}=await collaborate(opts,review,noop)
    assert.deepEqual(values.draft.refs,[])
    assert.ok(values.measure)
  }
})

test('测量失败时仍保留独立检索，阻止生成草稿',async()=>{
  const {opts,actions,calls}=fixture()
  actions.segment=()=>{throw new Error('缺少模型')}
  const {values,errors}=await collaborate(opts,noop,noop)
  assert.deepEqual(calls,['segment','search'])
  assert.match(errors.draft,/缺少/)
  assert.equal(values.search.hits.length,1)
})

test('排除仅有主题词的前言，定向补查一次，仍不匹配时不引用',async()=>{
  for (const match of [true,false]) {
    const {opts,actions,calls}=fixture()
    const decisions=[]
    opts.decide=async ({approved})=>{decisions.push(approved)}
    const intro = {...hit,snippet:'甲状腺结节指南前言'}
    actions.search = ()=>({hits:[intro]})
    actions.refine = ({focus})=>{
      assert.match(focus,/长径/)
      return {hits:[intro,...(match?[hit]:[])]}
    }
    let count = 0
    const {values}=await collaborate(opts,async ({references})=>{
      count++
      assert.equal(references.length,1)
      assert.equal(references[0].snippet,hit.snippet)
      return result
    },noop)
    assert.equal(count,Number(match))
    assert.equal(calls.filter(id=>id==='refine').length,1)
    assert.deepEqual(decisions,[]) // Both branches have just one eligible tool at each step.
    assert.equal(values.draft.refs.length,Number(match))
  }
})

test('文档分支有两项可选时只调度一次，模型不能跨分支选择检索',async()=>{
  const {opts,actions,calls}=fixture()
  const decisions=[]
  opts.kind='report'
  opts.question='核对报告字段、定位原句并查阅相关文献'
  opts.steps=['report','passages','search']
  actions.read=()=>({text:'合成资料'})
  actions.report=()=>({message:'报告字段'})
  actions.passages=()=>({message:'对应原句'})
  opts.decide=async ({approved})=>{
    decisions.push(approved)
    return {action:'call',name:'search'}
  }
  await collaborate(opts,async()=>result,noop)
  assert.deepEqual(decisions,[['read','report','passages']])
  assert.equal(calls.filter(id=>id==='search').length,1)
  assert.deepEqual(calls.filter(id=>id!=='search'),['read','report','passages'])
})

test('复核期间取消后不会继续执行',async()=>{
  const {opts,controller,calls}=fixture()
  await assert.rejects(collaborate(opts,async()=>{controller.abort();return result},noop),{name:'AbortError'})
  assert.ok(!calls.includes('draft'))
})

