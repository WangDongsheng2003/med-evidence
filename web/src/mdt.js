import {request,readTool} from './client.js'
import {handlers,loadAttachment} from './assistantTools.js'
import {drawPreview,packPreview} from './vision.js'
import {packFields,blockMode,blockQuality} from './histology.js'
import {uploadStudy,closeStudy} from './studies.js'
import {routeImage} from './routeImage.js'

import {caseToolsFor,imageOptions} from './caseExecution.js'

export const departments = {
  radiology:'放射科', clinical:'临床科', ultrasound:'超声科', pathology:'病理科', qc:'报告质控'
}
export const specialties = Object.keys(departments).filter(id=>id!=='qc')
export const defaultTask = '核对各科资料与工具读数，指出冲突、缺项和需要人工复核的内容。'

export function reportOwner(text) {
  const patterns={
    pathology:/病理(?:检查|诊断|报告|所见)|免疫组化|镜下所见|染色结果/i,
    ultrasound:/超声(?:检查|报告|诊断|所见|提示)|声像图|探头频率/i,
    radiology:/放射(?:科|诊断)|磁共振|影像所见|(?:CT|MRI|胸片|X线)(?:平扫|增强|检查|报告|所见)/i,
    clinical:/临床记录|临床病历|检验(?:报告|结果|日期)|主诉|现病史|入院记录|化验单|血常规|TSH|HbA1c/i
  }
  const select=value=>specialties.filter(k=>patterns[k].test(value))
  const title=select(text.slice(0,60))
  const hits=title.length?title:select(text)
  return hits.length===1?hits[0]:''
}

export async function assignDocument(entry,question,signal) {
  if (!entry.text || entry.role) return entry
  try {
    const result=await request('/assistant/mdt/assign',{kind:'document',question,
      excerpt:entry.text.slice(0,600)},'POST',signal)
    if (specialties.includes(result.role)) return {...entry,role:result.role,suggestion:result.role,
      detail:entry.detail+' · '+(result.via || '模型建议')}
  } catch {signal?.throwIfAborted()}
  return entry
}

export async function stageMaterial(file,signal,{infer=true}={}) {
  if (!/\.(png|jpe?g|txt|pdf)$/i.test(file.name)) throw new Error('请选择文字版 PDF、TXT、PNG 或 JPG。')
  const attachment=await loadAttachment(file)
  if (!attachment.image) {
    const form=new FormData()
    form.set('file',file)
    const {text}=await readTool('/reports/import',form,signal)
    if (!text?.trim()) throw new Error('未能读取文字，请检查文件。')
    const role=reportOwner(text)
    const entry={file,role,text,suggestion:role,detail:'文字 · '+text.length+' 字'}
    return infer ? assignDocument(entry,'请按资料类型分配科室',signal) : entry
  }
  try {
    if (!infer) return {file,role:'',detail:'图片 · 待核对科室',deferredImage:true,
      width:attachment.image.width,height:attachment.image.height}
    const info=await routeImage(attachment,signal).catch(()=>null)
    signal.throwIfAborted()
    const modality=info?.axes?.modality
    const role=destination('image',modality?.code)
    return {file,role,suggestion:role,detail:modality?.label || '图片 · 请选择科室',
      regionHint:info?.axes?.body_region?.code,modality:modality?.code,
      width:attachment.image.width,height:attachment.image.height}
  } finally {attachment.image.close()}
}

export async function downloadCasePdf(data,images) {
  const res=await fetch('/assistant/mdt/pdf',{method:'POST',redirect:'error',mode:'same-origin',
    headers:{'Content-Type':'application/json','X-Med-Evidence':'local'},
    body:JSON.stringify({snapshot:data.snapshot,verified:true,images,figures:images?data.localFigures || {}:{}})})
  if (!res.ok) {
    const detail=(await res.json().catch(()=>null))?.detail
    throw new Error(typeof detail==='string'?detail:'请核对资料并重新生成报告。')
  }
  const link=document.createElement('a')
  link.href=URL.createObjectURL(await res.blob())
  link.download=data.case.number+'-v'+data.case.revision+'-会诊研究报告.pdf'
  link.click()
  setTimeout(()=>URL.revokeObjectURL(link.href),30000)
}

// This tab holds only the temporary random ticket. No documents or questions.
const activeKey='med-evidence-active-mdt'
export function activeCaseTicket() {
  try {
    const key=sessionStorage.getItem(activeKey)
    return /^[a-f0-9]{32}$/.test(key)?key:''
  } catch {return ''}
}
function allowReconnect() {
  try {
    const probe=activeKey+'-probe'
    sessionStorage.setItem(probe,'1')
    sessionStorage.removeItem(probe)
    return true
  } catch {return false}
}
export function clearCaseTicket(ticket) {
  try {if (ticket && activeCaseTicket()===ticket) sessionStorage.removeItem(activeKey)} catch {}
}
export function createCaseControl(signal,update) {
  let ticket,release,gate,cancelled,closed=false
  const state={status:'running',log:[],jobs:[],roles:{},round:0,stage:'准备资料',replans:[]}
  function publish(changes) {
    if (closed || signal.aborted) return
    Object.assign(state,changes)
    // A completed call or buffered stream frame may arrive after pause is
    // acknowledged. Retain it in sequence and publish on resume.
    if (gate && !changes.status) return
    update({...state})
  }
  function record(stage,event={}) {
    if (event.ticket) {
      ticket=event.ticket
      if (event.reconnect) {
        try {sessionStorage.setItem(activeKey,ticket)}
        catch {publish({error:'浏览器未允许暂存恢复凭据，刷新后无法继续。'})}
      }
    }
    const roles=event.participants?Object.fromEntries(event.participants.map(k=>[k,'waiting'])):{...state.roles}
    if (event.role && event.state) roles[event.role]=event.state
    const prefix=event.sender?departments[event.sender]+' → ':''
    const line=event.sender?prefix+departments[event.role]+' · '+event.stage:stage
    publish({roles,stage:line,round:event.round||state.round,jobs:event.jobs||state.jobs,
      step:Math.max(state.step||0,event.step||0),
      replans:event.replan ? [...state.replans,line] : state.replans,
      log:[...state.log.slice(-79),line]})
  }
  function cancel() {
    release?.()
    clearCaseTicket(ticket)
    if (ticket) cancelled=request('/assistant/mdt/control',{ticket,action:'cancel'},'POST',AbortSignal.timeout(30000)).catch(()=>{})
  }
  signal.addEventListener('abort',cancel,{once:true})
  async function checkpoint() {
    signal.throwIfAborted()
    while (gate) {
      await gate
      signal.throwIfAborted()
    }
  }
  async function toggle() {
    if (closed || signal.aborted || !['paused','running'].includes(state.status)) return
    const pause=state.status==='running'
    const previous=state.status
    publish({status:'changing',error:''})
    if (pause) gate=new Promise(resolve=>{release=resolve})
    try {
      if (ticket) {
        const response=await request('/assistant/mdt/control',{ticket,action:pause?'pause':'resume'},'POST',signal)
        if (response.state!==(pause?'paused':'running')) throw new Error('会诊已结束。')
      }
      if (!pause) {gate=null;release?.()}
      publish({status:pause?'paused':'running'})
    } catch (err) {
      if (pause) {gate=null;release?.()}
      publish({status:previous,error:err.message})
    }
  }
  return {checkpoint,record,toggle,
    get ticket(){return ticket},
    detach:()=>{if (activeCaseTicket() && ticket===activeCaseTicket()) signal.removeEventListener('abort',cancel)},
    get replans(){return state.replans || []},
    waitForStop:()=>cancelled,
    connecting:()=>publish({status:'connecting'}),
    attached:()=>publish({status:'running'}),
    close:()=>{closed=true;gate=null;release?.();signal.removeEventListener('abort',cancel)}}
}

export function isConsultation(text) {
  const value = text.replace(/\s/g,'')
  if (/(?:不|别|无需|不用|取消|停止).{0,6}(?:MDT|会诊)|(?:MDT|会诊)(?:是什么|怎么|如何|的|有用吗|什么意思|流程|指南)/i.test(value)) return false
  return /^(?:请|帮我|请帮我)?(?:启动|开启|发起|进行|组织|做一次)?(?:MDT(?:会诊)?|五科(?:室)?会诊|多(?:学科|科室|科)会诊|会诊)(?:[，。！：,:]|$)/i.test(value)
    || /(?:启动|开启|发起|进行|组织|做一次)(?:一次)?(?:MDT|五科室?|多学科|多科室?)?会诊/i.test(value)
}

export function destination(kind,modality) {
  if (['thyroid','report'].includes(kind) || modality==='ultrasound') return 'ultrasound'
  if (['pathology_he','pathology_ihc','microscopy'].includes(modality)) return 'pathology'
  if (kind==='study' || ['ct','xray','mri','pet','mammography','nuclear_medicine'].includes(modality)) return 'radiology'
  return kind==='document' ? 'clinical' : ''
}

export function radiologyModes(attachment,kind) {
  if (!attachment?.image || attachment.roi || kind==='thyroid') return []
  const study=attachment.study
  if (!study) return ['cxr']
  const {count,modality}=study.series[study.id]
  if (count===1 && ['CR','DX'].includes(modality)) return ['cxr']
  if (count<8) return []
  if (modality==='MR') return ['mri']
  const ct=['anatomy','lung','both']
  return modality==='CT'?ct:modality==='NIfTI'?[...ct,'mri']:[]
}

export function imagingIntent(text,modes) {
  const q=text.replace(/\s/g,'')
  if (/不做|不要|不必|不用|不需要|无需|仅查|只查|指南|文献|原理|是什么|取消|别做/.test(q)) return ''
  if (modes.includes('cxr') && /胸片|胸部X光|胸部X线|X光胸部/i.test(q) &&
      /分析|评分|识别|分类|标签|筛查|观察/.test(q)) return 'cxr'
  if (/磁共振|MRI?/i.test(q))
    return modes.includes('mri') && /分割|体积|勾画/.test(q)?'mri':''
  if (modes.length===1 && modes[0]==='mri' && !/CT/i.test(q) && /分割|体积|勾画/.test(q)) return 'mri'
  const lung=modes.includes('lung') && /肺结节|肺部结节/.test(q) && /检测|检出|寻找|筛查|候选|查找|定位|找出/.test(q)
    && !/不(?:检测|检出|寻找|筛查|查找|定位|找出)/.test(q)
  const anatomy=modes.includes('anatomy') && /器官|解剖|CT/i.test(q) && /分割|体积|勾画/.test(q)
    && !/不(?:分割|勾画)/.test(q)
  return lung && anatomy ? 'both' : lung ? 'lung' : anatomy ? 'anatomy' : ''
}

function imagingInput(config,attachment,kind) {
  const {mode,confirmed,resolution=6,role}=config
  if (!mode) return null
  if (role!=='radiology' || !confirmed || !radiologyModes(attachment,kind).includes(mode))
    throw new Error('请核对放射科工具和输入类型。')
  const study=attachment.study
  if (study) return {mode,confirmed,resolution:mode==='mri'?3:mode==='cxr'?6:resolution,token:study.token,series:study.id,
    ...(config.allowCoarser && resolution===3 && ['anatomy','both'].includes(mode) && {allow_coarser:true})}
  const canvas=document.createElement('canvas')
  drawPreview(canvas,attachment.image,attachment.region)
  return {mode,confirmed,image:packPreview(canvas)}
}

async function priorInput(config,imaging,signal) {
  const files=config.previousFiles
  if (!files?.length) return null
  if (!config.paired || !['cxr','mri','anatomy'].includes(imaging?.mode) || imaging.allow_coarser)
    throw new Error('请确认既往影像与当前检查可比。')
  if (imaging.mode==='cxr' && files.length===1 && /\.(png|jpe?g)$/i.test(files[0].name)) {
    const photo=await loadAttachment(files[0])
    try { return imagingInput(config,photo,'image') }
    finally { photo.image?.close() }
  }
  const study=await uploadStudy(files,signal)
  try {
    signal.throwIfAborted()
    if (study.series.length!==1) throw new Error('既往影像请只选择一个序列。')
    return imagingInput(config,{image:{},study},'study')
  } catch (error) {
    closeStudy(study.token)
    throw error
  }
}

export function caseTools(attachment,role,cache) {
  if (!attachment || !role) return []
  if (!attachment.image) return ['read']
  if (role==='clinical') throw new Error('请选择影像对应的专科。')
  if (attachment.study && attachment.roi && ['radiology','ultrasound'].includes(role))
    return role==='radiology'?['quality','box_measure']:['box_measure']
  if (attachment.study) return role==='radiology' ? ['quality','vision'] : ['vision']
  if (cache.measure && role==='ultrasound') return ['measure']
  if (attachment.roi && ['radiology','ultrasound'].includes(role)) return ['box_measure']
  return ['vision']
}

const stages = {read:'解析文档',quality:'核对序列质量',vision:'读取影像预览',
  measure:'复用超声测量',box_measure:'框选分割及测量'}

export function slideStats(rgba) {
  if (!rgba.length || rgba.length%4) throw new Error('局部图像数据无效。')
  let light=0, dark=0, min=255, max=0
  for(let i=0;i<rgba.length;i+=4) {
    const y=Math.round(0.299*rgba[i]+0.587*rgba[i+1]+0.114*rgba[i+2])
    if (y>=245) light++
    if (y<=10) dark++
    min=Math.min(min,y)
    max=Math.max(max,y)
  }
  const pct=n=>(400*n/rgba.length).toFixed(1)+'%'
  if (min===max) throw new Error('病理科图片的预览亮度没有变化，请核对原图，或移除图片后仅用文字会诊。')
  return '预览亮度范围 '+min+'–'+max+'，近白像素 '+pct(light)+'，近黑像素 '+pct(dark)+
    '。仅检查局部图像显示范围，不能据此判断组织成分。'
}

function slideCheck({image,region}) {
  const canvas=document.createElement('canvas')
  drawPreview(canvas,image,region)
  const {data}=canvas.getContext('2d').getImageData(0,0,canvas.width,canvas.height)
  return '局部视野 '+region.w+' × '+region.h+' px。'+slideStats(data)
}

function imagePrompt(role) {
  if (role==='pathology') return '这里只展示一张局部截图。用一两句话描述画面颜色、清晰度及局限。不可推断取材部位、染色类型、分型、分级或疾病。'
  if (role==='ultrasound') return '用一两句话描述超声预览可见的明暗分布与显示局限。不推断部位、侧别、诊断或测量值。'
  return '请只描述当前图中可见结构及显示质量，说明局限。不要提供诊断或治疗意见。'
}

export async function prepareCase(config, attachment, kind, cache, signal, phase) {
  const {team,question,role,notes,files,photos={},thyroidMeasure=false} = config
  const refresh=/重新(?:分割|测量|分析|推理|读取)|不(?:用|要)缓存/.test(question)
  const call=caseToolsFor(cache,signal,config.onTool,refresh)
  let visionDown=false
  const vision=(actions,photo,owner)=>call(photo.study?null:photo.file,'图像观察',imageOptions(photo,owner),async()=>{
    if (visionDown) throw new Error('本次已暂停图像观察，请检查本机视觉服务。')
    const {message}=await actions.vision({}).catch(error=>{
      if (!error.invalidOutput && (error.timedOut || error.disconnected || [502,503,504].includes(error.status))) {
        visionDown=true
        phase('视觉服务不可用，暂停本次其余图像观察，继续处理其他资料')
      }
      throw error
    })
    if (!message?.trim()) throw new Error('图像观察未返回内容。')
    return message
  })
  const sources = []
  const unavailable = []
  let firstError
  async function attempt(owner,tool,run) {
    await config.control?.checkpoint()
    signal.throwIfAborted()
    try {
      const result=await run()
      signal.throwIfAborted()
      return result
    } catch (error) {
      signal.throwIfAborted()
      if (error?.name==='AbortError') throw error
      firstError ??= error
      unavailable.push({role:owner,tool})
      phase(departments[owner]+' · 此项未完成，继续处理其他资料')
    }
  }
  const imaging=imagingInput(config,attachment,kind)
  const selected = team.filter(k=>specialties.includes(k))
  let histology
  if (config.histology && (!selected.includes('pathology') || (!photos.pathology &&
      !(role==='pathology' && kind==='image' && attachment?.image))))
    throw new Error('请先核对病理科图片与授权。')
  if (role && !selected.includes(role)) throw new Error('请先确认附件归属和参会科室。')
  if (attachment && role && !attachment.image && files[role]) throw new Error('同一科室仅可附一份文档，可将补充内容粘贴到文本框。')
  for (const key of selected) {
    if (!photos[key]) continue
    if (!['ultrasound','pathology'].includes(key) || (key===role && attachment?.image))
      throw new Error('每个专科只使用一张图片，请核对附件归属。')
    if (!/\.(png|jpe?g)$/i.test(photos[key].name)) throw new Error('专科图片请使用 PNG 或 JPG。')
  }
  const add = (role,tool,text,item,ocrReviewed=false) => {
    if (!selected.includes(role) || !text?.trim()) throw new Error('请检查科室归属和资料内容。')
    sources.push({role,tool,text:text.trim(),...(item && {item}),...(ocrReviewed && {ocr_reviewed:true})})
  }
  async function pictured(key,tool,text,photo,preview,item) {
    if (!config.onFigure || !globalThis.crypto?.subtle) return add(key,tool,text,item)
    if (!preview) {
      const canvas=document.createElement('canvas')
      drawPreview(canvas,photo.image,photo.region)
      preview=canvas.toDataURL('image/png')
    }
    const raw=preview.split(',')[1]
    const hash=await crypto.subtle.digest('SHA-256',Uint8Array.from(atob(raw),v=>v.charCodeAt(0)))
    add(key,tool,text,item)
    sources.at(-1).figure=Array.from(new Uint8Array(hash),v=>v.toString(16).padStart(2,'0')).join('')
    config.onFigure('E'+sources.length+'.1',raw)
  }
  function parse(file) {
    return call(file,'文档解析',[],async()=>{
      const text=await parseText(file)
      if (!text?.trim()) throw new Error('未提取到可用文字。')
      return text
    })
  }
  async function parseText(file) {
    if (!/\.(pdf|txt)$/i.test(file.name) || file.size>6*1024*1024)
      throw new Error('请选择不超过 6 MiB 的文字版 PDF 或 TXT。')
    const form = new FormData()
    form.set('file',file)
    const parsed=await readTool('/reports/import',form,signal,async()=>{
      await config.control?.checkpoint()
      signal.throwIfAborted()
      phase('文档读取服务暂不可用，重试一次')
      config.onTool?.({label:'文档解析',state:'重试一次',ms:0})
    })
    return parsed.text
  }
  function checkSlide(photo) {
    return attempt('pathology','slide',()=>{
      const stats=slideCheck(photo)
      if (config.histology) histology=packFields(photo,config.histology)
      add('pathology','slide',stats)
      return true
    })
  }
  async function inspect(key,photo,measure) {
    const actions=handlers({attachment:photo,kind:measure?'thyroid':'image',signal,
      history:[],question:imagePrompt(key)})
    if (measure) {
      phase(photo.scale?'超声科 · 按标尺测量候选区域':'超声科 · 甲状腺超声分割与像素测量')
      const preview=await attempt(key,'measure',async()=>{
        const reading=await call(photo.file,'超声分割与测量',imageOptions(photo,key),async()=>{
          const segment=await actions.segment()
          signal.throwIfAborted()
          await config.control?.checkpoint()
          phase('超声科 · 计算候选区域径线、面积与图像特征')
          const result=await actions.measure({segment,multi:true})
          if (!result.message?.trim()) throw new Error('未取得可用读数。')
          return {message:result.message,preview:result.preview || segment.preview}
        })
        await pictured(key,'measure',reading.message,photo,reading.preview)
        return reading.preview
      })
      if (preview || !config.roleFallback) return preview
      await config.control?.checkpoint()
      signal.throwIfAborted()
      phase('重新规划 · 测量未完成，改为描述预览，不估算尺寸',{replan:true})
      await attempt(key,'vision',async()=>pictured(key,'vision',await vision(actions,photo,key),photo))
      return
    }
    if (key==='pathology') {
      if (!await checkSlide(photo) || config.histology) return
    }
    phase(departments[key]+' · 读取局部图像')
    await attempt(key,'vision',async()=>pictured(key,'vision',await vision(actions,photo,key),photo))
  }
  // Prepare independent documents together. Append in team order to keep source IDs stable.
  const documents=new Map()
  await Promise.all(selected.filter(k=>files[k]).map(async key=>{
    phase(departments[key]+' · 解析文档')
    await attempt(key,'document',async()=>{
      const text=await parse(files[key])
      if (!text?.trim()) throw new Error('未提取到可用文字。')
      documents.set(key,text)
    })
  }))
  let outline
  for (const key of selected) {
    await config.control?.checkpoint()
    signal.throwIfAborted()
    if (notes[key]?.trim()) add(key,'note',notes[key])
    if (documents.has(key)) add(key,'document',documents.get(key))
    if (photos[key]) {
      const measure=key==='ultrasound' && thyroidMeasure
      const tool=key==='pathology'?'slide':measure?'measure':'vision'
      let photo
      try {
        await attempt(key,tool,async()=>{photo=await loadAttachment(photos[key])})
        if (!photo) continue
        signal.throwIfAborted()
        const preview=await inspect(key,photo,measure)
        if (preview) outline=preview
      } finally { photo?.image.close() }
    }
  }
  if (attachment && role) {
    const actions = handlers({attachment,kind,signal,history:[],question:imagePrompt(role)})
    const auto=role==='ultrasound' && attachment.image && !attachment.study && !attachment.roi && thyroidMeasure
    if (auto) outline=await inspect(role,attachment,true)
    const pathImage=role==='pathology' && attachment.image
    const skipSlide=pathImage && (!await checkSlide(attachment) || config.histology)
    const tools=imaging ? (attachment.study ? ['quality'] : []) :
      config.boxApproved===false && attachment.roi ? caseTools({...attachment,roi:null},role,{}) : caseTools(attachment,role,cache)
    for (const tool of auto || skipSlide ? [] : tools) {
      await config.control?.checkpoint()
      signal.throwIfAborted()
      phase(departments[role]+' · '+stages[tool])
      if (tool==='read') {
        await attempt(role,'document',async()=>add(role,'document',(!refresh && cache.read?.text) || await parse(attachment.file)))
      } else if (tool==='box_measure') {
        const completed=await attempt(role,tool,async()=>{
          const mask = (!refresh && cache.box) || await actions.box()
          signal.throwIfAborted()
          const reading = (!refresh && cache.box_measure) || await actions.box_measure({box:mask})
          signal.throwIfAborted()
          cache.box=mask
          cache.box_measure=reading
          delete cache.segment
          delete cache.measure
          await pictured(role,tool,reading.message,attachment,mask.overlay)
          outline=mask.overlay
          return true
        })
        if (!completed && config.roleFallback) {
          await config.control?.checkpoint()
          signal.throwIfAborted()
          phase('重新规划 · 框选测量失败，改为描述预览，不估算尺寸',{replan:true})
          await attempt(role,'vision',async()=>pictured(role,'vision',await vision(actions,attachment,role),attachment))
        }
      } else if (tool==='vision') {
        await attempt(role,tool,async()=>pictured(role,tool,await vision(actions,attachment,role),attachment))
      } else {
        const result = tool==='measure' ? cache.measure : await actions[tool]({})
        add(role,tool,result.message)
      }
    }
  }
  const bundle=config.bundle || []
  if (bundle.length>6) throw new Error('一次最多补充 6 份资料。')
  for (const [index,entry] of bundle.entries()) {
    await config.control?.checkpoint()
    signal.throwIfAborted()
    const owner=entry.role
    if (!selected.includes(owner)) throw new Error('请核实补充资料的科室归属。')
    phase(departments[owner]+' · 处理补充资料 '+(index+1))
    if (entry.text) {
      add(owner,'document',entry.text,index+1,entry.ocrReviewed)
    } else {
      if (owner==='clinical') throw new Error('图片需要指定影像科室。')
      let photo
      try {
        photo=await loadAttachment(entry.file)
        const actions=handlers({attachment:photo,kind:'image',signal,history:[],question:imagePrompt(owner)})
        await pictured(owner,'vision',await vision(actions,photo,owner),photo,null,index+1)
      } catch (err) {
        signal.throwIfAborted()
        firstError ??= new Error('补充图片 '+(index+1)+' 分析未完成，请核对图片与本机视觉服务后重试。')
        unavailable.push({role:owner,tool:'vision',item:index+1})
        phase('补充图片 '+(index+1)+' 分析未完成，继续核对其余资料')
      } finally {photo?.image?.close()}
    }
  }
  if (config.whole && blockMode(config.whole)==='quality') {
    if (histology || photos.pathology || (role==='pathology' && attachment?.image))
      throw new Error('请单独处理该组病理图块。')
    phase('病理科 · 染色未确认，仅核对图块显示范围')
    add('pathology','slide',blockQuality(config.whole))
  } else if (config.whole) {
    const {width,height,tiles,anchor,confirmed}=config.whole
    if (blockMode(config.whole)!=='fields' || !confirmed || !tiles?.length || histology || photos.pathology || (role==='pathology' && attachment?.image))
      throw new Error('请确认一份脱敏 H&E 切片和参考视野。')
    const source=config.whole.separate?{separate_blocks:true}:{origins:tiles.map(t=>[t.x,t.y])}
    histology={confirmed_he:true,width,height,anchor,...source,tiles:tiles.map(t=>t.rgb)}
    add('pathology','slide',config.whole.separate?
      tiles.length+' 个独立图块，每块 '+width+' × '+height+' px，仅对照首帧中心 224 × 224 px。':
      '大切片 '+width+' × '+height+' px，分区抽取 '+tiles.length+' 个原始视野，未覆盖全片。')
  }
  for (const owner of ['ultrasound','radiology']) {
    const prior=config.priorReports?.[owner]?.trim()
    if (!prior || !selected.includes(owner)) continue
    if (!sources.some(s=>s.role===owner && ['note','document'].includes(s.tool)))
      throw new Error('请先提供'+departments[owner]+'本次报告，再加入既往资料。')
    add(owner,'previous',prior)
  }
  if (config.previousText?.trim()) {
    if (!sources.some(s=>s.role==='clinical' && ['note','document'].includes(s.tool)))
      throw new Error('请先提供本次临床记录，再加入既往资料。')
    add('clinical','previous',config.previousText)
  }
  if (outline) config.onOutline?.(outline)
  signal.throwIfAborted()
  if (!imaging && !histology && !sources.some(s=>!['slide','quality'].includes(s.tool)) && firstError) throw firstError
  if (!sources.length && !imaging) throw new Error('请至少提供一份与所选科室对应的脱敏资料。')
  if (config.previousFiles?.length) phase('放射科 · 核对既往影像')
  const previous_imaging=await priorInput(config,imaging,signal)
  if (sources.reduce((n,r)=>n+r.text.length,0)>160000) {
    closeStudy(previous_imaging?.token)
    throw new Error('病例文字超过 16 万字，请减少资料后重试。')
  }
  return {team,question,sources,...(config.previousCase && {revision_of:config.previousCase.snapshot}),
    ...(config.referenceQuery?.trim() && {reference_query:config.referenceQuery.trim()}),
    ...(config.automatic && {automatic:true}),...(previous_imaging && {previous_imaging}),
    ...(imaging && {imaging}),...(histology && {histology}),
    ...(unavailable.length && {unavailable})}
}

export async function runConference(body,signal,phase,control,reconnect=false) {
  if (/sk-[a-z0-9_-]{12,}/i.test(JSON.stringify(body))) throw new Error('资料中可能含有密钥，请移除后重试。')
  await control?.checkpoint()
  control?.connecting()
  const path=reconnect?'/assistant/mdt/reconnect':Array.isArray(body.documents)?'/assistant/mdt/supplement':'/assistant/mdt'
  const res=await fetch(path,{method:'POST',signal,mode:'same-origin',redirect:'error',
    headers:{'Content-Type':'application/json','X-Med-Evidence':'local',
      ...(control && allowReconnect()?{'X-Case-Reconnect':'1'}:{})},body:JSON.stringify(body)})
  if (!res.ok) {
    if (reconnect && res.status===410) clearCaseTicket(body.ticket)
    if (res.status===429) throw new Error('上一场会诊尚未结束，请稍后重试。')
    const detail=(await res.json().catch(()=>null))?.detail
    if (typeof detail==='string') throw new Error(detail)
    throw new Error('请检查资料长度、科室权限及本机服务。')
  }
  const reader=res.body.pipeThrough(new TextDecoderStream()).getReader()
  let pending=''
  try {
    for (;;) {
      const {value,done}=await reader.read()
      if (done) throw new Error('会诊中断，未生成完整记录。')
      const lines=(pending+value).split('\n')
      pending=lines.pop()
      for (const line of lines) {
        const data=JSON.parse(line)
        if (data.error || data.result) clearCaseTicket(control?.ticket)
        if (data.error) throw new Error(data.error)
        if (data.result) return reconnect?data:data.result
        phase([data.stage,departments[data.role]].filter(Boolean).join(' · '),data)
        if (data.ticket) control?.attached()
      }
    }
  } finally { await reader.cancel().catch(()=>{}) }
}

export function auditLines(result) {
  const models=(result.readings || []).map(r=>'['+r.ref+'] '+r.model+' · '+r.via+' · '+r.seconds+' 秒')
  return ['会诊编号 '+result.room,...models,...result.roles.map(row=>[
    departments[row.role]+' · '+row.text, '复核 · '+row.review,
    ...(row.comparisons?.length ? ['参与核对 · '+row.comparisons.map(i=>result.comparisons[i].title).join('、')] : []),
    '收到意见 · '+result.deliveries.filter(([,to])=>to===row.role).map(([from])=>departments[from]).join('、'),
    '运行编号 '+row.runs.join(' / ')
  ].join('\n'))]
}

