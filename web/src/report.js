export const sample = {
  current: '甲状腺右叶上极见实性低回声结节，大小约 1.2×0.8×0.6 cm，边界清晰，形态规则。\n左叶中部见囊实性结节，约 8×5 mm，边界尚清晰。',
  previous: '左叶中部见囊实性结节，约 0.8×0.5 cm，形态规则。\n右叶上极可见实性低回声结节，约 10×7×5 mm，边界清晰，形态规则。',
}

export const toolNames = {
  extract_nodules: '提取结节',
  check_report: '核对缺项',
  compare_reports: '复查对比',
}

export function eligible(row, prior) {
  return !!(row.maximum_mm && prior.maximum_mm && row.site && prior.site && row.site[0] === prior.site[0])
}

function cell(value) {
  const text = String(value ?? '')
  const safe = /^\s*[=+\-@＝＋－＠]/.test(text) && typeof value !== 'number' ? "'" + text : text
  return '"' + safe.replaceAll('"', '""') + '"'
}

export function reportCSV(data) {
  const table = [['检查','记录号','原文行号','位置','尺寸 mm','最大径 mm','成分','回声','边界','形态',
    '原文分级','未提取字段','核对提示','上次记录号','最大径差值 mm','原文']]
  for (const key of ['current','previous']) {
    const group = data[key]
    if (!group) continue
    for (const row of group.rows) {
      const comparison = key === 'current' && data.comparisons?.find(c => c.current === row.id)
      const missing = group.checks?.find(c => c.id === row.id)?.missing
      table.push([key === 'current' ? '本次' : '上次',row.id,row.line,row.site+row.level,
        row.dimensions_mm.join(' × '),row.maximum_mm,row.composition,row.echo,row.margin,row.shape,
        row.recorded_grade,missing?.join('、'),row.warnings.join('；'),comparison?.previous,comparison?.delta_mm,row.quote])
    }
  }
  return '\uFEFF' + table.map(row => row.map(cell).join(',')).join('\r\n')
}
