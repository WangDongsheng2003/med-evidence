import { dimensions } from './geometry.js'

export const labels = {
  segment: '本机分割', reuse: '复用掩膜', measure: '测量大小', features: '提取特征', search: '检索文献',
}

export function stepsFor(tools, hasMask) {
  if (!Array.isArray(tools) || !tools.length ||
      tools.some(id => !['segment','measure','features','search'].includes(id))) return []
  const steps = ['measure', 'features', 'search'].filter(id => tools.includes(id))
  if (tools.some(id => id !== 'search')) steps.unshift(hasMask ? 'reuse' : 'segment')
  return steps
}

export function suggestedQuery(text) {
  const terms = text.match(/微钙化|钙化|点状强回声|彗星尾|垂直位|水平位|纵横比|高宽比|边缘|回声|实性|长径|短径|最大径|直径|面积|大小|分级|分类|测量|[AC]-?TI-?RADS/gi)
  if (/亮点|微钙化|点状强回声|彗星尾/.test(text)) return '甲状腺结节 微钙化 点状强回声 彗星尾伪像'
  return '甲状腺结节 超声 ' + (terms ? [...new Set(terms)].join(' ') : '测量 最大径 垂直位 边缘 回声')
}

const issues = {
  missing: '点选处已不在前景内，请重新点选。',
  empty: '没有前景，请调整选框或分割阈值。',
  full: '选区全为前景，请检查轮廓和阈值。',
  failed: '区域计算失败，请重新打开图片。',
}

export function describeRegion(geometry, scale, steps, selected) {
  if (!geometry) return null
  if (geometry.issue || !geometry.area) return { error: issues[geometry.issue] || issues.failed }
  const parts = [selected ? '点选区域' : '最大区域']
  if (geometry.components > 1) parts.push('共 ' + geometry.components + ' 块，请核对选区')
  if (geometry.touchesEdge) parts.push('触及边缘，可能被截断')
  const result = { region: parts.join(' · ') }
  if (steps.includes('measure')) {
    const physical = dimensions(geometry, scale)
    const d = physical || dimensions(geometry)
    const unit = physical ? ' mm' : ' px'
    const axes = d.long == null ? '无可用中心径线' :
      '中心长短径 ' + d.long.toFixed(2) + ' × ' + d.short.toFixed(2) + unit
    result.measure = axes + '，面积 ' + (physical ? d.area.toFixed(2) : d.area) + unit + '²'
  }
  if (steps.includes('features')) {
    const f = geometry.features
    if (f) result.features = '高宽比 ' + f.height_width_ratio.toFixed(3) +
      '，灰度均值 ' + f.gray.mean.toFixed(1) + '，' +
      (f.bright ? '亮点候选 ' + f.bright.count + ' 处' : '区域过小，未筛亮点')
  }
  return result
}
