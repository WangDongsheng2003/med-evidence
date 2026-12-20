import { request, streamQA } from './client.js'
import { checkFormat } from './calipers.js'
import { answerText, findPassages } from './assistantPlan.js'
import { predict, segmentStatus } from './localSegment.js'
import { restore } from './maskEdit.js'
import { grayscale } from './imageFeatures.js'
import { drawPreview, packPreview, recentTurns } from './vision.js'
import { describeRegion, suggestedQuery } from './imageTools.js'
import { draftInputs, verifyPassage } from './imageDraft.js'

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

function geometryFor({image,region}, pixels, signal) {
  const {width,height} = image
  const canvas = document.createElement('canvas')
  canvas.width = width
  canvas.height = height
  const ctx = canvas.getContext('2d')
  ctx.drawImage(image,0,0)
  const gray = grayscale(ctx.getImageData(0,0,width,height).data)
  canvas.width = 0
  const worker = new Worker(new URL('./geometry.worker.js',import.meta.url),{type:'module'})
  let stop
  return new Promise((resolve,reject) => {
    stop = () => reject(signal.reason)
    signal.addEventListener('abort',stop,{once:true})
    worker.onmessage = event => resolve(event.data)
    worker.onerror = () => reject(new Error('区域计算失败，请在超声原图中核对。'))
    worker.postMessage({pixels,width,height,region,gray,anchor:null},[gray.buffer])
    worker.onmessageerror = worker.onerror
  }).finally(() => {signal.removeEventListener('abort',stop); worker.terminate()})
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

export function handlers({attachment, kind, question, history, managed, signal,
  scope, session, provider, approve, onText}) {
  const {file,image,region} = attachment || {}
  const post = (path,body) => request(path,body,'POST',signal)
  async function search(query,k) {
    const {hits} = await post('/search',{question:query,k,...(managed ? scope : {})})
    return {hits,query,message:hits.length ? '候选资料需对照原文核实。' : '没有匹配原文。'}
  }
  return {
    async read() {
      const form = new FormData()
      form.set('file',file)
      const {text} = await post('/reports/import',form)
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
    async measure({segment}) {
      const geometry = await geometryFor(attachment,segment.pixels,signal)
      const steps = ['measure','features']
      const region = describeRegion(geometry,null,steps,false)
      if (region.error) throw new Error(region.error)
      return {facts:draftInputs(geometry,{scale:null,steps,selected:false}),
        message:[region.region,region.measure,region.features,'未标定，仅显示像素。'].filter(Boolean).join('\n')}
    },
    async search() {
      const query = kind === 'thyroid' && /相关指南|相关文献|相关依据/.test(question)
        ? suggestedQuery(question) : question
      return search(query,3)
    },
    async refine({search:original}) {
      const short = original.query.replace(/请|帮我|相关|查找|检索|一下|指南|文献|依据|资料|知识库|[，。！？]/g,' ').trim()
      const query = short && short !== original.query ? short : (kind === 'thyroid' ?
        '甲状腺超声 测量' : original.query.split(/[\s，。]+/)[0].slice(0,12))
      const result = await search(query || original.query,5)
      if (!result.hits.length) result.message = '未检索到相关原文，请换一个关键词。'
      return result
    },
    async draft({measure,search,refine}) {
      const facts = measure.facts
      if (!facts?.measurement) throw new Error('缺少有效测量，未生成草稿。')
      const {description,review} = await post('/ultrasound/draft',facts)
      const refs = []
      for (const hit of (refine || search)?.hits || []) {
        try {
          const raw = await request('/evidence/' + encodeURIComponent(hit.evidence_id),null,'GET',signal)
          const quote = verifyPassage(hit,raw)
          refs.push({...quote,page:hit.page})
        } catch { signal.throwIfAborted() }
      }
      const warning = facts.touches_edge ? '选区触边，请调整选框后重新核对。' : ''
      return {refs,message:[description,review,warning, !refs.length ? '无已回读的参考资料。' : ''].filter(Boolean).join('\n')}
    },
    async vision(values) {
      const canvas = document.createElement('canvas')
      drawPreview(canvas,image,region,values.segment?.pixels)
      const result = await post('/vision/ask',{...packPreview(canvas),question,
        history:recentTurns(history),cropped:!!attachment.roi,outline:!!values.segment, facts:values.measure?.facts ?? null})
      return {message:result.answer}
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
