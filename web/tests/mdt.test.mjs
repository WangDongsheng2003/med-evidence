import {test} from 'node:test'
import assert from 'node:assert/strict'
import {createCaseControl, isConsultation, destination, caseTools, prepareCase, runConference, auditLines, imagingIntent, radiologyModes, slideStats} from '../src/mdt.js'
import {orderSteps} from '../src/assistantPlan.js'
import {fields,histologyIntent,packFields,stageBlocks} from '../src/histology.js'
import {reportOwner,stageMaterial} from '../src/mdt.js'

test('TIFF 图块独立读取，检查重名、跨编号和重复视野，重核时需重新确认',async t=>{
  const part=(name,value)=>new File([value],name)
  const a=part('42_02.TIF','second'), b=part('42_01.tiff','first')
  const signal=new AbortController().signal
  await assert.rejects(stageBlocks([a,b,part('99.jpg','other')],signal),/不同病例/)
  await assert.rejects(stageBlocks([a,a],signal),/重名/)
  await assert.rejects(stageBlocks([a],signal),/2 至 16/)
  t.mock.method(globalThis,'fetch',async (url,opt)=>{
    assert.equal(url,'/assistant/pathology-block')
    assert.equal(opt.headers['Content-Type'],'application/octet-stream')
    return Response.json({width:400,height:400,x:88,y:88,rgb:await opt.body.text()})
  })
  await assert.rejects(stageBlocks([a,part('42_03.tif','second')],signal),/重复/)
  const {blocks}=await stageBlocks([a,b],signal)
  const cfg={team:['pathology','qc'],role:'',files:{},notes:{},whole:blocks,question:'对照'}
  const prepare=()=>prepareCase(cfg,null,'none',{},signal,()=>{})
  await assert.rejects(prepare(),/确认/)
  blocks.confirmed=true
  const body=await prepare()
  assert.equal(body.histology.separate_blocks,true)
  assert.deepEqual(body.histology.tiles,['first','second'])
  assert.ok(!body.histology.origins)
  assert.equal(body.sources.length,1)
  assert.ok(!JSON.stringify(body).includes('42_'))
})

test('case material staging avoids guessing mixed reports and preserves separate document IDs',async t=>{
  assert.equal(reportOwner('超声检查 病理报告'),'')
  assert.equal(reportOwner('报告基本信息'),'')
  assert.equal(reportOwner('超声报告'),'ultrasound')
  assert.equal(reportOwner('MRI检查'),'radiology')
  assert.equal(reportOwner('临床记录。取材日期 2026-01-01。'),'clinical')
  assert.equal(reportOwner('免疫组化'),'pathology')
  const signal=new AbortController().signal
  t.mock.method(globalThis,'fetch',async url=>{
    assert.equal(url,'/reports/import')
    return Response.json({text:'检验日期 2026-01-02。TSH 2.5 mIU/L。'})
  })
  const a=await stageMaterial(new File(['xx'],'local-name.txt'),signal)
  assert.equal(a.role,'clinical')
  const input={question:'核对检验',team:['clinical','qc'],notes:{},files:{},bundle:[a,{...a,text:'主诉：模拟。'}],
    previousCase:{snapshot:'b'.repeat(48)}}
  const prepare=data=>prepareCase(data,null,'none',{},signal,()=>{})
  const body=await prepare(input)
  assert.deepEqual(body.sources.map(s=>s.item),[1,2])
  assert.equal(body.revision_of,input.previousCase.snapshot)
  assert.ok(!JSON.stringify(body).includes('local-name'))
  await assert.rejects(prepare({...input,team:['ultrasound','qc']}),/科室归属/)
  await assert.rejects(prepare({...input,bundle:Array(7).fill(a)}),/最多/)
})

test('a broken additional image cannot discard a separate report or overwrite its source',async()=>{
  const signal=new AbortController().signal
  const input={team:['radiology','qc'],notes:{},files:{},question:'查看影像所见',
    bundle:[{role:'radiology',text:'模拟影像报告。'},{role:'radiology',file:new File(['broken'],'broken.png')}]}
  const body=await prepareCase(input,null,'none',{},signal,()=>{})
  assert.deepEqual(body.unavailable,[{role:'radiology',tool:'vision',item:2}])
  assert.equal(body.sources.length,1)
  assert.equal(body.sources[0].item,1)
  assert.ok(!JSON.stringify(body).includes('broken.png'))
})

test('pairing requires consent, MRI uses 3 mm and slide fields keep original origins',async()=>{
  const signal=new AbortController().signal
  const attachment={image:{},study:{id:0,token:'a'.repeat(48),series:[{modality:'MR',count:20,spacing:[1,1,1],warnings:[]}]}}
  const config={team:['radiology','clinical','pathology','qc'],question:'核对',role:'radiology',mode:'mri',confirmed:true,
    notes:{clinical:'本次 TSH 2 mIU/L'},previousText:'既往 TSH 3 mIU/L',files:{},
    whole:{width:9000,height:2400,anchor:1,confirmed:true,tiles:[{x:100,y:200,rgb:'a'},{x:8000,y:1500,rgb:'b'}]}}
  const call=c=>prepareCase(c,attachment,'study',{},signal,()=>{})
  const data=await call(config)
  assert.equal(data.imaging.resolution,3)
  assert.equal(data.sources.find(r=>r.tool==='previous').text,config.previousText)
  assert.deepEqual(data.histology.origins,[[100,200],[8000,1500]])
  await assert.rejects(call({...config,previousFiles:[{}]}),/既往影像/)
  await assert.rejects(call({...config,whole:{...config.whole,confirmed:false}}),/切片/)
  await assert.rejects(call({...config,notes:{}}),/本次临床记录/)
})

test('H&E grid stays at native scale and cannot be assigned to general tasks',async()=>{
  assert.deepEqual(fields(448,224),[{x:0,y:0},{x:224,y:0}])
  assert.deepEqual(fields(224,100),[])
  assert.equal(fields(960,980).length,16)
  assert.deepEqual(fields(960,980)[15],{x:728,y:745})
  assert.ok(histologyIntent('检索这张病理图的相似视野'))
  assert.ok(!histologyIntent('不要检索相似病理视野'))
  assert.throws(()=>orderSteps('image',['histology']))
  assert.throws(()=>packFields({image:{width:448,height:224}},{confirmed:false,anchor:0}))
  const input={team:['clinical','qc'],role:'',question:'核对病理',notes:{},files:{},histology:{confirmed:true}}
  await assert.rejects(prepareCase(input,null,'none',{},new AbortController().signal,()=>{}),/授权/)
})

test('radiology tools require matching data and are not in the ordinary task runner',()=>{
  const modes=(modality,count)=>radiologyModes({image:{},study:{id:0,series:[{modality,count}]}},'study')
  assert.deepEqual(modes('CT',1),[])
  assert.deepEqual(modes('MR',32),['mri'])
  assert.equal(imagingIntent('MRI 器官分割',modes('NIfTI',32)),'mri')
  assert.equal(imagingIntent('MRI 器官分割',modes('CT',32)),'')
  assert.deepEqual(modes('DX',1),['cxr'])
  assert.deepEqual(radiologyModes({image:{},roi:{}},'image'),[])
  assert.deepEqual(radiologyModes({image:{}},'thyroid'),[])
  assert.equal(imagingIntent('分析正位胸片标签',modes('DX',1)),'cxr')
  assert.equal(imagingIntent('检测肺结节并分割 CT 解剖结构',modes('CT',30)),'both')
  assert.equal(imagingIntent('分割 CT 器官',modes('NIfTI',30)),'anatomy')
  assert.equal(imagingIntent('不要检测肺结节',modes('CT',30)),'')
  assert.equal(imagingIntent('查肺结节检测指南',modes('CT',30)),'')
  assert.throws(()=>orderSteps('study',['lung']))
  assert.throws(()=>orderSteps('image',['cxr']))
})

test('CT analysis needs separate confirmation and passes just a series ticket and quality record',async()=>{
  const attachment={image:{},study:{id:0,token:'abc',series:[{count:30,modality:'CT',spacing:[1,1,1],warnings:[]}]}}
  const input={team:['radiology','qc'],question:'检测肺结节',role:'radiology',mode:'lung',notes:{},files:{}}
  const prepare=()=>prepareCase(input,attachment,'study',{},new AbortController().signal,()=>{})
  await assert.rejects(prepare(),/核对/)
  input.confirmed=true
  const result=await prepare()
  assert.deepEqual(result.imaging,{token:'abc',series:0,mode:'lung',confirmed:true,resolution:6})
  assert.deepEqual(result.sources.map(s=>s.tool),['quality'])
  Object.assign(input,{allowCoarser:true,mode:'both',resolution:3})
  assert.equal((await prepare()).imaging.allow_coarser,true)
  input.resolution=6
  assert.equal((await prepare()).imaging.allow_coarser,undefined)
  Object.assign(input,{resolution:3,mode:'lung'})
  assert.equal((await prepare()).imaging.allow_coarser,undefined)
  input.role='ultrasound'
  await assert.rejects(prepare(),/核对/)
})

test('explicit conference requests open the form, ordinary questions stay in chat',()=>{
  for (const q of ['请发起五科室会诊，核对读数','MDT 会诊','帮我对该病例进行多学科会诊','会诊'])
    assert.equal(isConsultation(q),true,q)
  for (const q of ['MDT 是什么','多学科会诊流程','请不要发起会诊','先只看图','查询会诊记录'])
    assert.equal(isConsultation(q),false,q)
})

test('route by modality, require a decision on an unclassified image',()=>{
  assert.equal(destination('image','pathology_ihc'),'pathology')
  assert.equal(destination('image','ultrasound'),'ultrasound')
  assert.equal(destination('study','ct'),'radiology')
  assert.equal(destination('image',undefined),'')
  assert.deepEqual(caseTools({image:{},study:{}},'radiology',{}),['quality','vision'])
  assert.throws(()=>caseTools({image:{}},'clinical',{}))
  assert.deepEqual(caseTools({image:{},roi:{}},'pathology',{}),['vision'])
})

const config = {team:['ultrasound','qc'],question:'核对测量',role:'ultrasound',
  notes:{clinical:'未选中的资料', ultrasound:' 手动记录 '},files:{}}

test('slide preview reports only numerical lightness checks',()=>{
  const info=slideStats(Uint8Array.of(0,0,0,255,255,255,255,255,50,50,50,255,220,220,220,255))
  assert.match(info,/0–255，近白像素 25.0%，近黑像素 25.0%/)
  assert.throws(()=>slideStats(new Uint8Array(0)))
  assert.throws(()=>slideStats(new Uint8Array(3)))
  assert.throws(()=>slideStats(Uint8Array.of(255,255,255,255)),/亮度没有变化/)
})

test('specialty images cannot overwrite a primary attachment or run for an excluded role',async()=>{
  const photos={ultrasound:{name:'preview.png'}}
  const prepare=(input,attachment)=>prepareCase(input,attachment,'image',{},new AbortController().signal,()=>{})
  await assert.rejects(prepare({...config,photos},{image:{}}),/只使用一张/)
  await assert.rejects(prepare({...config,photos:{ultrasound:{name:'image.pdf'}}},null),/PNG/)
  await assert.rejects(prepare({...config,team:['clinical','qc'],role:'',photos:{clinical:photos.ultrasound}},null),/专科/)
  const body=await prepare({...config,role:'',photos:{pathology:{name:'unselected.png'}}},null)
  assert.deepEqual(body.sources,[{role:'ultrasound',tool:'note',text:'手动记录'}])
})

test('use only the selected specialty and reuse measurements without uploading pixels or filenames',async()=>{
  const cache={box:{pixels:[1,2]},box_measure:{message:'25 px',facts:{unselected:true}}}
  const picture={image:{},roi:{},file:{name:'private.png'}}
  const signal=new AbortController().signal
  const result=await prepareCase(config,picture,'image',cache,signal,()=>{})
  assert.deepEqual(result,{team:config.team,question:config.question,sources:[
    {role:'ultrasound',tool:'note',text:'手动记录'},
    {role:'ultrasound',tool:'box_measure',text:'25 px'}]})
  await assert.rejects(prepareCase({...config,role:'clinical'},picture,'image',cache,signal,()=>{}),/归属/)
  await assert.rejects(prepareCase({...config,role:'',notes:{}},null,'none',{},signal,()=>{}),/至少/)
})

test('keep independent notes after a failed read without forwarding file or error details',async t=>{
  const file=new File(['broken'],'private.pdf')
  const input={...config,role:'',files:{ultrasound:file}}
  const prepare=(data,signal)=>prepareCase(data,null,'none',{},signal,()=>{})
  t.mock.method(globalThis,'fetch',async()=>new Response(JSON.stringify({detail:'private failure'}),{status:422}))
  const body=await prepare(input,new AbortController().signal)
  assert.deepEqual(body.unavailable,[{role:'ultrasound',tool:'document'}])
  assert.deepEqual(body.sources,[{role:'ultrasound',tool:'note',text:'手动记录'}])
  assert.doesNotMatch(JSON.stringify(body),/private|broken/)
  await assert.rejects(prepare({...input,notes:{}},new AbortController().signal))
  await assert.rejects(prepare(input,AbortSignal.abort()),{name:'AbortError'})
})

test('a broken image cannot silently trigger a substitute image model',async t=>{
  const file=new File(['broken'],'private.png')
  const network=t.mock.method(globalThis,'fetch',async()=>{throw new Error('unexpected request')})
  const body=await prepareCase({...config,role:'',photos:{ultrasound:file},thyroidMeasure:true},
    null,'none',{},new AbortController().signal,()=>{})
  assert.deepEqual(body.unavailable,[{role:'ultrasound',tool:'measure'}])
  assert.equal(network.mock.callCount(),0)
})

test('the stream handles split UTF-8 and rejects incomplete records',async t=>{
  const phases=[]
  let payload=''
  t.mock.method(globalThis,'fetch',async (url,opts)=>{
    assert.equal(url,'/assistant/mdt')
    assert.equal(opts.mode,'same-origin')
    assert.equal(opts.headers['X-Med-Evidence'],'local')
    assert.equal(opts.headers['X-DeepSeek-Key'],undefined)
    const bytes=new TextEncoder().encode(payload)
    return new Response(new ReadableStream({start(c){
      c.enqueue(bytes.slice(0,12))
      c.enqueue(bytes.slice(12))
      c.close()
    }}))
  })
  payload='{"stage":"独立分析","role":"ultrasound"}\n{"result":{"room":"abc"}}\n'
  const result=await runConference({},new AbortController().signal,s=>phases.push(s))
  assert.deepEqual(result,{room:'abc'})
  assert.deepEqual(phases,['独立分析 · 超声科'])
  payload='{"stage":"独立分析"}\n'
  await assert.rejects(runConference({},undefined,()=>{}),/中断/)
})

test('the offline audit shows actual senders and both runs',()=>{
  const lines=auditLines({room:'abc',roles:[{role:'qc',review:'核对',text:'查证',runs:['a','b']}],
    deliveries:[['pathology','qc'],['qc','clinical']]})
  assert.match(lines[1],/收到意见 · 病理科/)
  assert.match(lines[1],/a \/ b/)
  assert.doesNotMatch(lines[1],/临床科/)
})

test('concurrent document preparation cannot reorder case references',async t=>{
  const calls=[]
  let release
  const both=new Promise(resolve=>{release=resolve})
  t.mock.method(globalThis,'fetch',async (url,opts)=>{
    calls.push(url)
    const name=opts.body.get('file').name
    if (name==='one.txt') await both
    else release()
    return Response.json({text:name==='one.txt'?'模拟病史':'模拟取材'})
  })
  const body=await prepareCase({team:['clinical','pathology','qc'],role:'',automatic:true,question:'核对',
    notes:{},files:{clinical:new File(['a'],'one.txt'),pathology:new File(['b'],'two.txt')}},
    null,'none',{},new AbortController().signal,()=>{})
  assert.deepEqual(calls,['/reports/import','/reports/import'])
  assert.equal(body.automatic,true)
  assert.deepEqual(body.sources.map(s=>s.text),['模拟病史','模拟取材'])
})

test('retry only the unavailable reader once',async t=>{
  let calls=0
  t.mock.method(globalThis,'fetch',async()=>++calls===1?Response.json({detail:'busy'},{status:503}):Response.json({text:'已读取'}))
  const body=await prepareCase({...config,files:{ultrasound:new File(['a'],'a.txt')}},
    null,'none',{},new AbortController().signal,()=>{})
  assert.equal(calls,2)
  assert.equal(body.sources.at(-1).text,'已读取')
  assert.equal(body.unavailable,undefined)
})

test('pause before upload, resume in place and discard the stream ticket',async t=>{
  const controller=new AbortController()
  let state
  const control=createCaseControl(controller.signal,view=>{state=view})
  await control.toggle()
  let advanced=false
  const waiting=control.checkpoint().then(()=>{advanced=true})
  await Promise.resolve()
  assert.equal(advanced,false)
  await control.toggle()
  await waiting
  assert.equal(advanced,true)
  const commands=[]
  t.mock.method(globalThis,'fetch',async (url,opts)=>{
    assert.equal(url,'/assistant/mdt/control')
    assert.equal(opts.headers['X-Med-Evidence'],'local')
    const {ticket,action}=JSON.parse(opts.body)
    assert.equal(ticket,'a'.repeat(32))
    commands.push(action)
    return Response.json({state:action==='pause'?'paused':'running'})
  })
  control.record('已启动',{ticket:'a'.repeat(32)})
  await control.toggle()
  assert.equal(state.status,'paused')
  assert.doesNotMatch(JSON.stringify(state),/aaaaaaaa/)
  const size=state.log.length
  control.record('已完成当前调用',{step:1})
  assert.equal(state.log.length,size)
  assert.equal(state.stage,'已启动')
  await control.toggle()
  assert.equal(state.log.length,size+1)
  assert.equal(state.stage,'已完成当前调用')
  assert.equal(state.step,1)
  control.close()
  controller.abort()
  assert.deepEqual(commands,['pause','resume'])
})
