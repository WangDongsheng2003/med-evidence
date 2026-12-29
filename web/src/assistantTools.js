import { request, streamQA, readTool } from './client.js'
import {studyActions,requestedIndex} from './studies.js'
import {routeImage} from './routeImage.js'
import { checkFormat } from './calipers.js'
import { answerText, findPassages } from './assistantPlan.js'
import { predict, segmentStatus } from './localSegment.js'
import { restore } from './maskEdit.js'
import { grayscale } from './imageFeatures.js'
import { drawPreview, packPreview, recentTurns } from './vision.js'
import { describeRegion, suggestedQuery } from './imageTools.js'
import { boxObservation, draftInputs, verifyPassage } from './imageDraft.js'

export async function loadAttachment(file) {
  if (/\.(pdf|txt)$/i.test(file.name)) {
    if (file.size > 6*1024*1024) throw new Error('单份文字资料上限为 6 MiB。')
    return {kind:'document', file}
  }
  await checkFormat(file)
  const image = await createImageBitmap(file)
  const {width,height} = image
  if (width*height > 16777216 || Math.max(width,height) > 16384) {
    image.close()
    throw new Error('图片尺寸超过限制。')
  }
  return {kind:'image', file, image, region:{x:0,y:0,w:width,h:height}}
}

export async function unpackBoxMask(box, image) {
  const bytes = Uint8Array.from(atob(box.mask.split(',')[1]), ch => ch.charCodeAt(0))
  const bitmap = await createImageBitmap(new Blob([bytes],{type:'image/png'}))
  const canvas = document.createElement('canvas')
  try {
    if (bitmap.width !== image.width || bitmap.height !== image.height)
      throw new Error('掩膜尺寸与原图不一致，请重新分割。')
    canvas.width = image.width
    canvas.height = image.height
    const ctx = canvas.getContext('2d')
    ctx.drawImage(bitmap,0,0)
    const {data} = ctx.getImageData(0,0,image.width,image.height)
    const pixels = new Uint8Array(image.width*image.height)
    for (let i=0;i<pixels.length;i++) pixels[i] = data[4*i]
    return pixels
  } finally {
    canvas.width = 0
    bitmap.close()
  }
}

export function geometryFor({image,region,scale}, pixels, signal, multi=false) {
  signal.throwIfAborted()
  const {width,height} = image
  const canvas = document.createElement('canvas')
  canvas.width = width
  canvas.height = height
  const ctx = canvas.getContext('2d')
  ctx.drawImage(image,0,0)
  const gray = grayscale(ctx.getImageData(0,0,width,height).data)
  canvas.width = 0
  const worker = new Worker(new URL('./geometry.worker.js',import.meta.url),{type:'module'})
  let stop,timer
  return new Promise((resolve,reject) => {
    timer=setTimeout(()=>reject(new Error('区域计算超时，请缩小选区后重试。')),30000)
    stop = () => reject(signal.reason)
    signal.addEventListener('abort',stop,{once:true})
    worker.onmessage = event => resolve(event.data)
    worker.onerror = () => reject(new Error('区域计算失败，请在超声原图中核对。'))
    worker.postMessage({pixels,width,height,region,gray,anchor:null,multi,spacing:scale},[gray.buffer])
    worker.onmessageerror = worker.onerror
  }).finally(() => {clearTimeout(timer);signal.removeEventListener('abort',stop); worker.terminate()})
}

function reportText({current}) {
  const lines = [...current.alerts]
  for (const row of current.rows) {
    const missing = current.checks.find(c => c.id === row.id)?.missing
    const size = row.dimensions_mm.length ? row.dimensions_mm.join(' × ') + ' mm' : '尺寸待核'
    lines.push('#' + row.id + ' ' + ((row.site + row.level) || '位置待核') + ' · ' + size,
      '原文第 ' + row.line + ' 行　' + row.quote, ...row.warnings)
    if (missing?.length) lines.push('未提取到　' + missing.join('、'))
  }
  if (!current.rows.length) lines.push('未提取到可核对记录，请检查原文和资料类型。')
  return lines.join('\n')
}

export function handlers({attachment, kind, question, history, managed, signal, modality,
  scope, session, provider, approve, onText, chatHistory=[]}) {
  const {file,image,region,scale=null,calibration} = attachment || {}
  const post = (path,body) => request(path,body,'POST',signal)
  async function search(query,k) {
    const {hits} = await readTool('/search',{question:query,k,...(managed ? scope : {})},signal)
    return {hits,query,message:hits.length ? '候选资料需对照原文核实。' : '没有匹配原文。'}
  }
  async function references(result) {
    const refs = []
    for (const hit of result?.hits || []) {
      try {
        const raw = await request('/evidence/' + encodeURIComponent(hit.evidence_id),null,'GET',signal)
        const quote = verifyPassage(hit,raw)
        refs.push({...quote,page:hit.page})
      } catch { signal.throwIfAborted() }
    }
    return refs
  }
  return {
    ...(attachment?.study ? studyActions(attachment.study,question,signal) : {}),
    route:()=>routeImage(attachment,signal),
    async box() {
      if (!attachment.roi) throw new Error('请先点击「框选目标」，拖框后选择「使用选区」。')
      const {x,y,w,h} = attachment.roi
      const canvas = document.createElement('canvas')
      canvas.width = image.width
      canvas.height = image.height
      canvas.getContext('2d',{alpha:false}).drawImage(image,0,0)
      const png = await new Promise(resolve => canvas.toBlob(resolve,'image/png'))
      canvas.width = 0
      if (!png) throw new Error('图片编码失败，请换用较小的图片。')
      signal.throwIfAborted()
      const {mask,overlay,area_pixels} = await post('/assistant/box?' + new URLSearchParams({x,y,w,h}),png)
      return {mask:'data:image/png;base64,' + mask,overlay:'data:image/png;base64,' + overlay,count:area_pixels,
        message:'青框为选区，红色为候选区域，共 ' + area_pixels + ' 像素。请核对边界。'+(calibration || '未标定物理尺寸。')}
    },
    async box_measure({box}) {
      const pixels = await unpackBoxMask(box,image)
      const {width,height} = image
      // The prompt box guides segmentation. Do not crop the resulting mask to it.
      const region = {x:0,y:0,w:width,h:height}
      const g = await geometryFor({image,region,scale},pixels,signal)
      if (g.total !== box.count) throw new Error('掩膜像素数核对失败，请重新分割。')
      const steps = ['measure','features']
      const result = describeRegion(g,scale,steps,false)
      if (result.error) throw new Error(result.error)
      const {x,y,w,h} = attachment.roi
      const {left,right,top,bottom} = g.bounds
      const outside = left<x || right>x+w || top<y || bottom>y+h
      const facts = draftInputs(g,{scale,steps,selected:false})
      return {lines:g.lines,width,height,facts,outside,calibration,message:[
        result.region + ' · ' + result.measure,
        facts.features && '高宽比 '+facts.features.ratio+'，灰度均值 '+facts.features.mean,
        outside && '候选区域超出选框，请核对边界。',
        calibration || '未标定，无法换算毫米。'
      ].filter(Boolean).join('\n')}
    },
    async box_draft({box_measure,search,reviewed}) {
      const message = boxObservation(box_measure,kind,modality)
      const refs = reviewed ? await references(search) : []
      return {message,refs}
    },
    async read() {
      const form = new FormData()
      form.set('file',file)
      const {text} = await readTool('/reports/import',form,signal)
      return {text}
    },
    async passages({read}) {
      const rows = findPassages(read.text,question)
      return {message:rows.length ? rows.map(r => '第 ' + r.line + ' 行　' + r.quote).join('\n') :
        '未找到匹配原句。请用原文中的关键词追问，或展开全文核对。'}
    },
    async report({read}) {
      return {message:reportText(await post('/reports/run',{current:read.text,tool:'check_report'}))}
    },
    async segment() {
      const status = await segmentStatus(signal)
      if (!status.ready) throw new Error(status.message || '请检查本机分割模型。')
      const result = await predict(image,region,true,status,signal)
      const pixels = restore(result.scores,result.box,region,image.width,image.height,0.5)
      const canvas = document.createElement('canvas')
      drawPreview(canvas,image,region,pixels)
      const count = pixels.reduce((n,v) => n + Number(!!v),0)
      if (!count || count === region.w * region.h) throw new Error('未得到有效候选轮廓，请调整选区后重试。')
      return {result,pixels,preview:canvas.toDataURL(),message:'青色线为候选轮廓。请核对是否圈中了目标。'}
    },
    async measure({segment,multi=false}) {
      const geometry = await geometryFor(attachment,segment.pixels,signal,multi)
      const steps = ['measure','features']
      if (geometry.issue==='tiny') throw new Error('没有面积达到 16 像素的候选区域，请核对轮廓。')
      const description = describeRegion(geometry,scale,steps,false)
      if (description.error) throw new Error(description.error)
      if (multi) {
        const canvas=document.createElement('canvas')
        drawPreview(canvas,image,region,segment.pixels)
        const ctx=canvas.getContext('2d')
        ctx.font='bold 16px sans-serif'
        ctx.textAlign='center'
        ctx.textBaseline='middle'
        const lines=geometry.regions.map((item,index)=>{
          const x=(item.center.x-region.x)*canvas.width/region.w
          const y=(item.center.y-region.y)*canvas.height/region.h
          ctx.fillStyle='#063d43'
          ctx.beginPath()
          ctx.arc(x,y,11,0,Math.PI*2)
          ctx.fill()
          ctx.fillStyle='white'
          ctx.fillText(String(index+1),x,y)
          const d=describeRegion(item,scale,steps,true)
          return ['区域 '+(index+1),d.measure,d.features,item.touchesEdge && '触及边缘，可能被截断'].filter(Boolean).join(' · ')
        })
        return {preview:canvas.toDataURL(),message:['共 '+geometry.components+' 块，按面积列出最多 5 个候选区域（至少 16 像素）。',
          ...lines,calibration || '未标定，仅显示像素。'].join('\n')}
      }
      return {facts:draftInputs(geometry,{scale,steps,selected:false}),
        message:[description.region,description.measure,description.features,calibration || '未标定，仅显示像素。'].filter(Boolean).join('\n')}
    },
    async search() {
      let query = question
      if (/相关指南|相关文献|相关依据|协同分析|协作复核|联合复核/.test(question)) {
        if (kind==='thyroid' || kind==='image' && /甲状腺.*超声|超声.*甲状腺/.test(question)) query = suggestedQuery(question)
        else if (kind==='image' && /测量|大小|长径|短径/.test(question) &&
                 !/甲状腺|回声|钙化|血流|穿刺|分级|分割方法/.test(question))
          query = [modality?.label,'测量 长径 短径'].filter(Boolean).join(' ')
      }
      return search(query,3)
    },
    async refine({search:original,focus}) {
      const short = original.query.replace(/请|帮我|相关|查找|检索|一下|指南|文献|依据|资料|知识库|[，。！？]/g,' ').trim()
      const query = short && short !== original.query ? short : (kind === 'thyroid' ?
        '甲状腺超声 测量' : original.query.split(/[\s，。]+/)[0].slice(0,12))
      const result = await search(focus || query || original.query,5)
      if (!result.hits.length) result.message = '未检索到相关原文，请换一个关键词。'
      return result
    },
    async draft({measure,search,refine,reviewed}) {
      const facts = measure.facts
      if (!facts?.measurement) throw new Error('缺少有效测量，未生成草稿。')
      const {description,review} = await post('/ultrasound/draft',facts)
      const refs = await references(refine || search)
      if (reviewed) return {refs,message:[description,review].join('\n')}
      const warning = facts.touches_edge ? '选区触边，请调整选框后重新核对。' : ''
      return {refs,message:[description,review,warning, !refs.length ? '无已回读的参考资料。' : ''].filter(Boolean).join('\n')}
    },
    async vision(values) {
      if (attachment.study && requestedIndex(question,attachment.study)!==attachment.study.index)
        throw new Error('请在「查看序列与切片」中选定这一层，再进行看图问答。')
      const canvas = document.createElement('canvas')
      drawPreview(canvas,image,region,values.segment?.pixels)
      const result = await post('/vision/ask',{...packPreview(canvas),question,
        history:recentTurns(history),cropped:!!attachment.roi,outline:!!values.segment, facts:values.measure?.facts ?? null})
      return {message:result.answer}
    },
    async chat() {
      const body = {question,provider,history:session ? chatHistory : []}
      let key = ''
      if (provider === 'deepseek') {
        const preview = await post('/assistant/chat/preview',body)
        key = await approve(preview)
        signal.throwIfAborted()
        body.confirmation = preview.confirmation
      }
      const result = await request('/assistant/chat',body,'POST',signal,key)
      return {...result,provider}
    },
    async answer() {
      const body = {question,provider,...scope,...(session ? {session} : {})}
      let key = ''
      if (managed && provider === 'deepseek') {
        const preview = await post('/qa/preview',body)
        if (!preview.offline) {
          key = await approve(preview)
          signal.throwIfAborted()
          body.confirmation = preview.confirmation
        }
      }
      const result = managed ? await streamQA(body,key,signal,onText) :
        session ? await post('/agent',{question,session,plan:true}) :
          await post('/ask',{question,focus:true,verify_parts:true})
      return {...result,message:answerText(result.answer)}
    },
  }
}
