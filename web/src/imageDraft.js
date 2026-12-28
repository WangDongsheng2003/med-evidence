import { dimensions } from './geometry.js'

function round(value, places) {
  if (value == null) return null
  const rounded = Number(value.toFixed(places))
  return rounded === 0 && value > 0 ? value : rounded
}

export function draftInputs(g, run) {
  if (!g?.area || g.issue) return null
  const features = run.steps.includes('features') && g.features
  const measure = run.steps.includes('measure')
  if (!measure && !features) return null
  const mm = dimensions(g, run.scale)
  const d = mm || dimensions(g)
  return {
    components:g.components, selected:run.selected, touches_edge:g.touchesEdge,
    measurement:measure ? {
      unit:mm ? 'mm' : 'px', area:round(d.area, 2), long:round(d.long, 2), short:round(d.short, 2),
    } : null,
    features:features ? {
      ratio:round(features.height_width_ratio, 3), mean:round(features.gray.mean, 1),
      bright:features.bright?.count ?? null,
    } : null,
  }
}

export function localRecord(run, region, input) {
  const scope = [run.mask, run.edits ? '手工修正 ' + run.edits + ' 次' : '', region.region]
  if (input.measurement) scope.push(input.measurement.unit === 'mm' ? '已手动标定' : '未标定，仅记录像素')
  return {
    scope:scope.filter(Boolean).join(' · '),
    facts:[region.measure, region.features].filter(Boolean).join('\n'),
  }
}

// The model never supplies measurement values or units for this record.
export function boxObservation(reading, kind, modality) {
  const {facts, outside, width, height} = reading || {}
  const m = facts?.measurement
  const calibrated=m?.unit==='mm' && reading.calibration
  if ((!calibrated && m?.unit !== 'px') || !(m.area>0) || !Number.isFinite(m.area))
    throw new Error('缺少有效的框选测量，未生成草稿。')
  const source = kind==='thyroid' ? '甲状腺超声（手动选择）' :
    modality?.label ? modality.label+'（模型候选，待核对）' : '单张影像（类型未确认）'
  const axes = m.long>0 && m.short>0 ? '中心长短径 '+m.long+' × '+m.short+' '+m.unit : '未获得有效中心径线'
  const f = facts.features
  const checks = [facts.components>1 && '存在多个区域，请确认测量对象',
    facts.touches_edge && '轮廓触及原图边缘',outside && '轮廓超出选框',
    calibrated ? '请核对标定、轮廓与径线' : '请核对轮廓与径线，未标定，无法换算毫米']
  return [
    '影像　'+source+'，'+width+' × '+height+' px',
    '范围　框选分割，共 '+facts.components+' 个连通区域，测量最大区域',
    '读数　'+axes+'，面积 '+m.area+' '+m.unit+'²',
    calibrated && '标定　'+reading.calibration,
    f && '特征　高宽比 '+f.ratio+'，灰度均值 '+f.mean,
    '复核　'+checks.filter(Boolean).join('。')+'。',
    '仅供研究，不用于临床诊断。'
  ].filter(Boolean).join('\n')
}

export function verifyPassage(hit, quote) {
  if (!hit.snippet || hit.evidence_id !== quote.evidence_id || quote.page !== hit.page ||
      !quote.text.startsWith(hit.snippet)) throw new Error('文献已变化，请重新检索。')
  return {id:quote.evidence_id, text:quote.text}
}

export function reportSections(record, draft, description, notes, references) {
  const changed = draft.description !== description
  const parts = [
    ['选区与标定', record.scope],
    ['工具原始读数', record.facts],
    ['观察描述（' + (changed ? '人工编辑' : draft.origin) + '）', description.trim()],
    ['复核提示', draft.review],
  ]
  if (notes.trim()) parts.push(['人工备注', notes.trim()])
  if (references.length) {
    references.forEach(({id, text}, i) => parts.push(['背景参考 [' + (i + 1) + '] · 人工选取',
      text + '\n本地证据编号 ' + id]))
  }
  return parts
}

export function reportText(...args) {
  const body = reportSections(...args).map(row => row.join('\n')).join('\n\n')
  return '超声影像观察记录 · 研究草稿\n仅供研究，不用于临床诊断。\n\n' + body + '\n'
}
