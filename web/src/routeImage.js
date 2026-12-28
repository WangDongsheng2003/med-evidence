import { request } from './client.js'
import { drawPreview, packPreview } from './vision.js'
import {tools} from './assistantPlan.js'

export function nextTasks(kind,available,count,modality,hasBox=false) {
  const enabled = id=>tools[id].kinds.includes(kind) && available.includes(id)
  const result=[]
  if (hasBox && enabled('box_draft') && !['document','medical_chart'].includes(modality)) {
    const lookup = enabled('search') ? '、查找相关文献' : ''
    result.push('框选分割并测量，提取特征'+lookup+'，生成观察草稿')
  }
  if (enabled('quality')) result.push('检查影像质量和层间距')
  if (enabled('montage') && count>1) result.push('多层对照')
  if (kind==='thyroid' && !result.length && (!modality || modality==='ultrasound')) {
    if (enabled('measure') && enabled('draft') && enabled('search'))
      result.push('测量大小，查找相关指南并生成观察草稿')
    else if (enabled('measure')) result.push('测量大小')
    else if (enabled('segment')) result.push('分割目标区域')
  }
  if (enabled('vision')) result.push(kind==='study'?'描述当前切片':'描述图中明暗分布')
  return result
}

export function routeMessage({axes,note}) {
  const lines = []
  for (const [key,title] of [['modality','模态'],['body_region','部位'],['view','视图']]) {
    const item = axes[key]
    if (!item) continue
    const source = item.source==='metadata' ? 'DICOM 字段' :
      item.source==='modality_consistency_rule' ? '模态规则' :
        '模型相对分数 '+Number(item.score).toFixed(2)
    lines.push(title+'　'+item.label+'（'+source+'）')
  }
  if (!lines.length) lines.push('暂无可用的模态信息。')
  if (note) lines.push(note+'，未推断缺失信息。')
  if (Object.values(axes).some(a=>a.source==='biomedclip_zero_shot'))
    lines.push('模型仅比较预设标签，分数不代表诊断概率。')
  if (axes.modality?.code==='ultrasound') lines.push('超声类型不代表甲状腺部位，请核对原图。')
  return lines.join('\n')
}

export async function routeImage(attachment,signal) {
  const {image,study} = attachment
  const canvas = document.createElement('canvas')
  drawPreview(canvas,image,{x:0,y:0,w:image.width,h:image.height})
  const body = packPreview(canvas)
  if (study) Object.assign(body,{token:study.token,series:study.id})
  const info = await request('/assistant/route',body,'POST',signal)
  return {...info,message:routeMessage(info)}
}
