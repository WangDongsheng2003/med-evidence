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
