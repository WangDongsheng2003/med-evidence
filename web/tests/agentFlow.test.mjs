import assert from 'node:assert/strict'
import test from 'node:test'
import {caseRoute,caseGoal,suggestedTerms,buildConfig,progressStep,propose,liveEntry,imageChoices} from '../src/agentFlow.js'

test('case checks on one report still require a plan, simple lookups keep their route',()=>{
  const route=(question,extra={})=>caseRoute({kind:'document',question,...extra})
  for (const q of ['取材到接收相隔几天？','只核对报告尺寸和单位，不要整理时间线。','请整理检验结果']) {
    assert.equal(route(q),'prepare')
    assert.equal(route(q,{standalone:true}),'')
    assert.equal(route(q,{kind:'none'}),'')
    assert.equal(route(q,{active:true}),'follow')
  }
  assert.equal(route('只查取材日期原文'),'')
  assert.equal(route('定位原文，核对标本号'),'')
  assert.equal(route('不要会诊，整理时间线'),'')
})

test('原图分析进入会诊，明确限制优先，测量和文献可独立关闭',()=>{
  const question='帮我分析一下这张图片'
  for(const kind of ['image','thyroid','study']) assert.equal(caseRoute({kind,question}),'prepare')
  assert.equal(caseRoute({kind:'image',question:'不用分析，只查指南'}),'')
  assert.equal(caseRoute({kind:'image',question:'只描述这张图片'}),'')
  const input={entries:[{main:true,role:'ultrasound'}],kind:'image',question}
  assert.deepEqual(imageChoices(input),['thyroid','vision'])
  for (const question of ['分析这张前列腺超声','不要分割，帮我分析','分析图片，不需要测量']) {
    assert.deepEqual(imageChoices({...input,question}),['vision'])
  }
  assert.deepEqual(imageChoices({...input,available:['vision']}),['vision'])
  assert.deepEqual(imageChoices({...input,attachment:{roi:{}}}),['box','vision'])
  assert.deepEqual(imageChoices({...input,attachment:{study:{}}}),['vision'])
  assert.equal(suggestedTerms(question,['ultrasound'],true,'thyroid'),'甲状腺 超声 测量')
  assert.equal(suggestedTerms('分析图片，不要查文献',['ultrasound'],true,'thyroid'),'')
})

test('专科工具依赖模态、部位和可用组件，保留仅预览',()=>{
  const study=modality=>({study:{id:0,series:[{modality}]}})
  const base={entries:[{main:true,role:'radiology'}],modes:['anatomy','lung','both','mri'],question:'分析这张图'}
  assert.deepEqual(imageChoices({...base,attachment:study('CT')}),['anatomy','vision'])
  assert.deepEqual(imageChoices({...base,attachment:study('CT'),question:'分析胸部CT'}),['anatomy','lung','both','vision'])
  assert.deepEqual(imageChoices({...base,attachment:study('MR')}),['mri','vision'])
  assert.deepEqual(imageChoices({...base,attachment:study('NIfTI')}),['vision'])
  const he={...base,kind:'image',entries:[{main:true,role:'pathology'}],attachment:{image:{width:448,height:224}}}
  assert.deepEqual(imageChoices(he),['fields','vision'])
  assert.deepEqual(imageChoices({...he,recognition:{axes:{modality:{code:'pathology_ihc'}}}}),['vision'])
})

test('同批超声和病理图只在授权后分派一次，原件独立保留',()=>{
  const entries=[{role:'clinical',text:'主诉模拟'},{role:'pathology',file:{name:'slide.png'},width:672,height:224},
    {role:'ultrasound',file:{name:'us.png'}},{role:'radiology',text:'CT 所见模拟'}]
  assert.deepEqual(imageChoices({entries,question:'综合分析'}),['thyroid','vision'])
  const histology={anchor:0,confirmed:true}
  const cfg=buildConfig({entries,thyroidMeasure:true,histology})
  assert.equal(cfg.photos.pathology,entries[1].file)
  assert.equal(cfg.photos.ultrasound,entries[2].file)
  assert.deepEqual(cfg.bundle,[entries[0],entries[3]])
  assert.equal(buildConfig({entries,thyroidMeasure:true}).bundle.length,3)
  assert.equal(entries.length,4)
})

test('联合任务、普通操作和已授权的专科流程分别执行',()=>{
  const route=(question,options)=>caseRoute({kind:'image',question,...options})
  assert.equal(route('测量目标区域，结合指南生成报告'),'prepare')
  assert.equal(route('综合分析这份资料，核对证据并生成报告',{kind:'document'}),'prepare')
  assert.equal(route('帮我分析这张图片，测量目标区域，并结合相关指南生成一份报告。'),'prepare')
  assert.equal(route('只检索相关指南，不生成报告'),'')
  assert.equal(route('分割 MRI 解剖结构',{consult:true}),'manual')
  assert.equal(route('描述图片'),'')
  assert.equal(route('你好',{kind:'none'}),'')
  assert.equal(route('确诊并出报告',{batch:true}),'deny')
  assert.equal(route('上面的依据是什么',{active:true}),'follow')
  assert.equal(route('重新会诊',{active:true}),'revise')
  assert.equal(route('测量大小',{active:true,standalone:true}),'')
})
test('检索只使用主题词，明确拒绝时跳过',()=>{
  assert.equal(suggestedTerms('编号 A056，结合文献，生成报告',['clinical']),'临床')
  assert.equal(suggestedTerms('测量并参考指南',['ultrasound'],true),'甲状腺 超声 测量')
  assert.equal(suggestedTerms('不要查指南，生成报告',['clinical']),'')
  assert.equal(caseGoal('不测量只出报告').measure,false)
})
test('多份资料只把一张授权超声图交给分割工具，不重复读取',()=>{
  const entries=[{role:'clinical',text:'模拟'},{role:'ultrasound',file:{name:'image.png'}}]
  const initial=buildConfig({entries,thyroidMeasure:false,roleFallback:true})
  assert.equal(initial.bundle.length,2)
  assert.equal(initial.roleFallback,false)
  const selected=buildConfig({entries,thyroidMeasure:true,roleFallback:true})
  assert.deepEqual(selected.bundle,[entries[0]])
  assert.equal(selected.photos.ultrasound,entries[1].file)
  assert.equal(selected.automatic,true)
  assert.ok(selected.team.includes('qc'))
})
test('同一文档使用解析缓存，明确科室无需再调用模型',async()=>{
  const entries=await propose({kind:'document',attachment:{file:{}},cache:{read:{text:'病理报告。模拟文字。'}}})
  assert.equal(entries[0].role,'pathology')
  assert.equal(progressStep({jobs:[]}),1)
  assert.equal(progressStep({stage:'报告质控'}),2)
  assert.equal(progressStep({stage:'回查本地文献'}),3)
})

test('影像识别未完成可先选择科室，迟到的识别结果不覆盖用户选择',async()=>{
  const [entry]=await propose({question:'生成报告',kind:'image',attachment:{file:{},image:{}},recognition:{pending:true}})
  assert.equal(entry.pending,true)
  const recognition={axes:{modality:{code:'ultrasound',label:'超声'}}}
  assert.equal(liveEntry(entry,'image',recognition).role,'ultrasound')
  assert.equal(liveEntry({...entry,role:'pathology',manual:true},'image',recognition).role,'pathology')
  assert.equal(liveEntry({...entry,role:'',manual:true},'image',recognition).role,'')
})
