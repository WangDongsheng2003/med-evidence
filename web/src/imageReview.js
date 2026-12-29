import {distance} from './calipers.js'
import {drawPreview} from './vision.js'
import {loadAttachment,handlers,unpackBoxMask,geometryFor} from './assistantTools.js'

export function reviewSources(items) {
  return items.filter(i=>['ultrasound','radiology'].includes(i.role)).flatMap(item=>
    [{key:item.ref,item},...item.rows.map(row=>({key:row.key,item,row})),
      ...(item.image_lines || []).map(excerpt=>({key:excerpt.key,item,excerpt}))])
}

const sideOf=({row,excerpt})=>excerpt?.side || (row?.site?.startsWith('峡')?'峡部':row?.site?.[0])

export function possibleMatches(sources,link) {
  if (!link.day || link.source) return []
  return sources.filter(s=>s.item.kind==='检查' && s.item.date===link.day &&
    (link.side?sideOf(s)===link.side:s.key===s.item.ref) && !compatibility(s,link).conflict)
}

export function compatibility(source,link,scale) {
  const reasons=[]
  const {item,row}=source || {}
  const date=item?.kind==='检查' && item.date
  const side=source && sideOf(source)
  const mod=link.frame?.modality
  if (!item) return {conflict:'',reasons:['尚未选择检查']}
  if (mod && !['NIfTI','DICOM','OT','SC'].includes(mod) && (mod==='US')!==(item.role==='ultrasound'))
    return {conflict:'序列模态与检查科室不符。',reasons:[]}
  if (date && link.day && date!==link.day) return {conflict:'影像与报告的检查日期不同。',reasons:[]}
  if (side && link.side && side!==link.side) return {conflict:'影像侧别与报告目标不符。',reasons:[]}
  if (!row) reasons.push(source.excerpt?'仅定位原文':'仅关联检查')
  else if (row.warnings.length || !row.dimensions_mm.length) reasons.push('报告读数待核')
  if (!date || !link.day) reasons.push('检查日期未核对')
  if (row && (!side || !link.side)) reasons.push('侧别未核对')
  if (!link.plane || link.plane==='其他') reasons.push('切面未核对')
  if (!scale) reasons.push('缺少标定')
  if (!link.points || distance(link.points)<1) reasons.push('未完成两点复测')
  return {conflict:'',reasons}
}

export function frameOf({study,scale}) {
  if (!study) return null
  return {modality:study.series[study.id].modality,series:study.id+1,number:study.index+1,pitch:scale || null}
}

export async function loadReviewImage(file) {
  if (!/\.webp$/i.test(file.name)) {
    const attachment=await loadAttachment(file)
    if (!attachment.image) throw new Error('请选择图片文件。')
    return attachment
  }
  const head=new DataView(await file.slice(0,12).arrayBuffer())
  if (file.size>16*1024**2 || head.byteLength!==12 || head.getUint32(0)!==0x52494646 || head.getUint32(8)!==0x57454250)
    throw new Error('请选择 16 MiB 以内的 WebP 图片。')
  const image=await createImageBitmap(file)
  const {width:w,height:h}=image
  if (w*h>16777216 || Math.max(w,h)>16384) {
    image.close()
    throw new Error('图片尺寸超过限制。')
  }
  return {image,kind:'image',region:{x:0,y:0,w,h},file}
}

// Deduplicate the decoded picture, not its filename or container metadata.
export async function fingerprint(image) {
  const c=document.createElement('canvas')
  c.width=image.width
  c.height=image.height
  const ctx=c.getContext('2d')
  ctx.drawImage(image,0,0)
  const pixels=ctx.getImageData(0,0,c.width,c.height).data
  c.width=0
  const dimensions=new Uint32Array([image.width,image.height])
  const raw=new Uint8Array(pixels.byteLength+dimensions.byteLength)
  raw.set(new Uint8Array(dimensions.buffer))
  raw.set(pixels,dimensions.byteLength)
  return digest(raw)
}

async function digest(raw) {
  const bytes=new Uint8Array(await crypto.subtle.digest('SHA-256',raw))
  return Array.from(bytes,b=>b.toString(16).padStart(2,'0')).join('')
}

export async function preview({image,region},points) {
  const c=document.createElement('canvas')
  drawPreview(c,image,region)
  if (points) {
    const ctx=c.getContext('2d')
    ctx.lineWidth=2
    ctx.strokeStyle='#ffdc50'
    ctx.beginPath()
    for (const p of points) ctx.lineTo(p.x*c.width/image.width,p.y*c.height/image.height)
    ctx.stroke()
  }
  const url=c.toDataURL('image/jpeg',0.84)
  const id=await digest(Uint8Array.from(atob(url.split(',')[1]),ch=>ch.charCodeAt(0)))
  return {url,id}
}

export async function contours(attachment,roi,signal) {
  const tools=handlers({attachment:{...attachment,roi},kind:attachment.kind,question:'',signal})
  const pixels=roi?await unpackBoxMask(await tools.box(),attachment.image):(await tools.segment()).pixels
  const g=await geometryFor(attachment,pixels,signal,true)
  if (!g.regions?.length) throw new Error('没有可用候选区域，请核对原图或调整框选。可继续手动复测。')
  return {pixels,regions:g.regions,method:roi?'框选分割':'甲状腺超声分割'}
}
