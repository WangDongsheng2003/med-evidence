import {request,readTool} from './client.js'
import {assignDocument,destination,reportOwner,specialties,stageMaterial} from './mdt.js'

const forbidden=/sk-[a-z0-9_-]{12,}|确诊|良恶性|诊断一下|开药|治疗方案|判断.*恶性|自动分级/i
const excluded=/(?:不必|不要|不用|无需|别|不)(?:再|重新|自动)?(?:做|进行|启动|生成|写|出|安排)?(?:多科|MDT|综合|影像)?(?:会诊|报告|分析)|只(?:需|要)?(?:查|检索|搜|看原文)/i

// A general image request opens the case workflow. Explicit single operations
// (preview, lookup, measurement) keep their own paths.
export function imageGoal(question) {
  const q=question.replace(/\s/g,'')
  const analyze=/(分析|解读|评估|看一下|看看|帮我看|读片|阅片)/.test(q)
    && !excluded.test(q) && !/只(?:需|要)?(?:描述|预览|看图|识别|测量)|怎么分析|如何分析/.test(q)
  const skipSearch=/(?:不必|不要|不用|无需|别|不|跳过|取消)(?:再|需要)?(?:查|搜|检索|参考|找|结合|用|看|附|引|文献|指南|知识库)/.test(q)
  const previewOnly=/(?:不必|不要|不用|无需|别|不|取消|跳过)(?:再|需要|重新|自动|进行|做)*(?:测|量|分割|勾画|调|评分|检测|提取|使用工具|使用专科模型)|(?:仅|只)(?:需|要)?(?:看图|看这|描述|预览|观察|检查图块)/.test(q)
  return {analyze,skipSearch,previewOnly}
}

export const actionNames={
  vision:'本机预览观察',thyroid:'甲状腺超声分割、尺寸测量和特征提取',
  box:'框选分割与测量',cxr:'正位胸片评分',mri:'MRI 结构分割',
  anatomy:'CT 结构分割',lung:'肺结节候选检测',both:'肺结节检测和 CT 结构分割',
  fields:'H&E 相似视野检索'
}

export function fieldSource(entries,attachment,recognition) {
  const photos=entries.filter(e=>!e.text && e.role==='pathology')
  if (photos.length!==1) return null
  const photo=photos[0]
  if (photo.main && (attachment?.roi || attachment?.study)) return null
  const modality=photo.main?recognition?.axes?.modality?.code:photo.modality
  const {width,height}=photo.main?attachment.image:photo
  return modality!=='pathology_ihc' && Math.min(width,height)>=224 && Math.max(width,height)>=448 ? photo : null
}

export function imageChoices({entries,attachment,kind,question,modes,recognition,available}) {
  const {previewOnly}=imageGoal(question)
  const pictures=entries.filter(e=>!e.text)
  const main=pictures.find(e=>e.main)
  const us=pictures.filter(e=>e.role==='ultrasound')
  const axes=recognition?.axes
  const modality=axes?.modality?.code
  const region=us[0]?.main?axes?.body_region?.code:us[0]?.regionHint
  const nonThyroid=region && region!=='neck' && !us[0].manual && kind!=='thyroid' && !question.includes('甲状腺')
  const ready=id=>!available || available.includes(id)
  const options=[]
  if (previewOnly || !pictures.length) return ['vision']
  if (attachment?.roi && ['radiology','ultrasound'].includes(main?.role) && ready('box')) options.push('box')
  else if (us.length===1 && !nonThyroid && !attachment?.study && !attachment?.roi && ready('segment') &&
    !/前列腺|乳腺|肝脏|肾脏|心脏|胎儿|非甲状腺|不是甲状腺/.test(question)) options.push('thyroid')
  else if (ready('histology') && !/(?:染色|H&E).{0,6}(?:待核|不明|不确定|未知|未确认)|免疫组化/i.test(question)
    && fieldSource(entries,attachment,recognition))
    options.push('fields')
  else if (main?.role==='radiology') {
    const chest=axes?.body_region?.code==='chest_lung' || /胸部|肺部|肺结节|胸片/.test(question)
    const type=attachment?.study?.series[attachment.study.id].modality
    if (modes.includes('cxr') && ready('cxr') && chest && axes?.view?.code!=='lateral' &&
      (modality==='xray' || /胸片|胸部X光/i.test(question))) options.push('cxr')
    if (type==='MR' && modes.includes('mri') && ready('mri')) options.push('mri')
    if (type==='CT' && modes.includes('anatomy')) {
      if (ready('anatomy')) options.push('anatomy')
      if (chest && ready('lung')) options.push('lung')
      if (options.includes('lung') && options.includes('anatomy')) options.push('both')
    }
  }
  return [...options,'vision']
}

export function caseGoal(question) {
  const q=question.replace(/\s/g,'')
  const search=/指南|文献|检索|知识库|循证|查依据/.test(q) &&
    !/(?:不必|不要|不用|无需|别|不)(?:再)?(?:查|搜|检索|参考|找|结合|需要|用|看|附|引)/.test(q)
  const measure=/测量|量一下|多大|大小|尺寸|面积|分割|提取.{0,5}特征|勾画/.test(q) &&
    !/(?:不必|不要|不用|无需|别|不)(?:再|重新|自动)?(?:测|量|分割|勾画)/.test(q)
  const report=/(?:写|生成|出|汇总|整理|形成|做|给|拟|制作|输出|撰写).{0,10}(?:报告|会诊意见|综合记录)|(?:多科|联合|综合)分析/.test(q)
  return {search,measure,report}
}

// Keep the original tools for single operations and explicit exclusions.
export function canReviewImages(batch) {
  return Array.isArray(batch) && batch.some(e=>e.text) && batch.some(e=>!e.text) &&
    batch.every(e=>e.text || (!e.blocks && /\.(png|jpe?g)$/i.test(e.file?.name)))
}

export function caseRoute({question,kind,consult,active,batch,standalone,modality,roi}) {
  const q=question.replace(/\s/g,'')
  if (!q) return ''
  if (forbidden.test(q)) return 'deny'
  if (!active && !standalone && !consult && canReviewImages(batch) &&
      /原图|影像|图像|图片|超声图|图文/.test(q) && /关联|核对|复核|对照|匹配/.test(q) &&
      !/不要|不用|无需|会诊|MDT|指南|综合分析|分割|仅检索/i.test(q)) return 'series'
  const reports=Array.isArray(batch) && batch.length && batch.every(item=>item.text)
  const history=/历次|多期|复诊|复查对比|随访对比|历史报告|病例摘要|检查变化|趋势图|报告摘要|导出.{0,8}PDF|对比.{0,8}(?:报告|结节|尺寸)|(?:报告|尺寸|结节).{0,6}(?:变化|对比|比较)/i.test(q)
  if (!active && !standalone && (reports || (!batch && ['document','report'].includes(kind))) && history &&
      !/指南|知识库|文献|会诊|MDT|仅检索|只查|查原文|影像分割/i.test(q)) return 'series'
  if (batch) return excluded.test(q)?'clarify':'prepare'
  if (active && !standalone && /^(?:请|帮我)?(?:补充资料重新会诊|重新会诊|再次会诊|更新会诊|再会诊|修改资料)/.test(q)) return 'revise'
  if (active && !standalone && !consult) return 'follow'
  if (excluded.test(q)) return ''
  if (active && consult) return 'revise'
  const {report,measure,search}=caseGoal(q)
  if (consult) return 'manual'
  if (kind==='none' || standalone) return ''
  if (kind==='study' && roi && measure) return 'prepare'
  if (['document','report'].includes(kind) && !/只定位|定位原文|仅检索|只找原句/.test(q)) {
    const interval=/(?:取材|接收|标本|采样|送检).{0,16}(?:日期|多久|相隔|间隔|几天|天数)/
    const check=/(?:核对|整理|对照|比较|计算|提取).{0,12}(?:报告尺寸|时间线|日期|标本号|目标号|检验|化验|TSH|CRP|单位|相隔)/i
    if (interval.test(q) || check.test(q)) return 'prepare'
  }
  if (['image','study','thyroid'].includes(kind) && imageGoal(q).analyze) return 'prepare'
  if (kind==='image' && measure && !roi && (modality==='ultrasound' || q.includes('甲状腺超声'))) return 'prepare'
  if (report || (measure && search && /分析|结合|综合/.test(q))) return 'prepare'
  return ''
}

export function suggestedTerms(question,roles,thyroid=false,action='',qualityOnly=false) {
  if (imageGoal(question).skipSearch || (!action && !caseGoal(question).search)) return ''
  // Only pass topic labels to the local index, never the report or file names.
  const keywords=['甲状腺','前列腺','乳腺','结节','胸部','肺结节','肺部','脑部','胸片','肝脏','肾脏','病理','视野','穿刺','超声','分级','测量','随访','检验','MRI','CT','磁共振']
  const imageOnly=qualityOnly && thyroid && !/(?:病理|染色)(?:科|学|切片|图块)?(?:相关|的)?(?:指南|规范|文献|依据)/.test(question)
  const common=keywords.filter(word=>question.toUpperCase().includes(word) && !(imageOnly && ['病理','视野'].includes(word)))
  if (thyroid) common.unshift('甲状腺','超声')
  const topics={thyroid:'测量',box:'影像 测量',fields:'病理 视野',anatomy:'CT 解剖',mri:'MRI 解剖',lung:'肺结节 CT',both:'肺结节 CT',cxr:'胸片'}
  if (topics[action]) common.push(...topics[action].split(' '))
  if (caseGoal(question).measure) common.push('测量')
  if (!common.length || common.join('')==='测量') {
    const subjects={radiology:'影像',clinical:'临床',ultrasound:'超声',pathology:'病理'}
    for (const role of roles) if (subjects[role]) common.unshift(subjects[role])
  }
  return [...new Set(common)].join(' ')
}

export function liveEntry(entry,kind,recognition) {
  if (!entry.pending) return entry
  const modality=recognition?.axes?.modality
  const role=entry.manual?entry.role:destination(kind,modality?.code) || entry.role
  const detail=recognition?.pending ? '正在识别，可先选择科室' : modality?.label || '请核对图片类型'
  return {...entry,role,detail:entry.manual?'已手动指定':detail}
}

export async function propose({question,kind,attachment,cache,recognition,bundle,signal,phase=()=>{}}) {
  if (bundle?.length) {
    if (!bundle.some(e=>e.deferredImage || (e.text && !e.role))) return bundle
    phase('本机模型判断未分配的科室')
    const assigned=[]
    for (const entry of bundle) {
      signal?.throwIfAborted()
      assigned.push(entry.deferredImage?await stageMaterial(entry.file,signal):await assignDocument(entry,question,signal))
    }
    return assigned
  }
  const image=!!attachment.image
  const modality=recognition?.axes?.modality
  const entry={file:attachment.file,main:true,detail:image?modality?.label || '影像':'文字报告'}
  if (!image) {
    phase('读取报告文字')
    if (!cache.read?.text) {
      const form=new FormData()
      form.set('file',attachment.file)
      const parsed=await readTool('/reports/import',form,signal,()=>phase('读取服务暂不可用，重试一次'))
      signal.throwIfAborted()
      if (!parsed.text?.trim()) throw new Error('未能读取文字，请检查文件。')
      cache.read={text:parsed.text}
    }
    entry.text=cache.read.text
  }
  let role=image ? destination(kind,modality?.code) : kind==='report'?'ultrasound':reportOwner(entry.text)
  if (kind==='image' && /甲状腺超声|甲状腺.{0,4}声像图/.test(question) && !role) role='ultrasound'
  if (image && recognition?.pending) return [{...entry,role,pending:true}]
  if (!role && !image) {
    phase('本机模型判断科室')
    return [await assignDocument({...entry,role,suggestion:role},question,signal)]
  }
  return [{...entry,role,suggestion:role}]
}

export function buildConfig({entries,question,referenceQuery,thyroidMeasure,roleFallback,mode,confirmed,box,histology}) {
  const main=entries.find(item=>item.main)
  const supplement=entries.filter(item=>!item.main && !item.blocks)
  const us=supplement.find(item=>!item.text && item.role==='ultrasound')
  const measure=thyroidMeasure && !(main?.role==='ultrasound' && !main.text)
  const slot=measure?us:null
  const slide=histology && supplement.find(item=>!item.text && item.role==='pathology')
  return {question,automatic:true,team:[...specialties,'qc'],role:main?.role||'',
    notes:{},files:{},photos:{...(slot && {ultrasound:slot.file}),...(slide && {pathology:slide.file})},
    bundle:supplement.filter(item=>item!==slot && item!==slide),referenceQuery,thyroidMeasure,histology,
    roleFallback:!!thyroidMeasure && roleFallback,boxApproved:!!box,mode,confirmed,resolution:6}
}

export function progressStep(event) {
  if (event.stage==='回查本地文献') return 3
  if (event.stage==='报告质控' || event.stage==='主智能体汇总' || event.round>=2) return 2
  if (event.jobs || event.round===1 || event.stage==='独立分析') return 1
  return 0
}
