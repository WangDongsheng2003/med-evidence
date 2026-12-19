// Score only local source IDs and text. Never send the expected pages to a model.
export function scoreAnswer(row, result, documents) {
  const sources = new Map(Object.entries(documents).map(([name, hash]) => [hash, name]))
  const pages = [...new Set(result.citations.map(c => sources.get(c.sha256) + '#' + c.page))]
  const positive = row.relevant.length > 0
  const refused = result.status === 'abstained' &&
    ['insufficient_evidence', 'no_hits', 'weak_overlap', 'unsupported_intent'].includes(result.reason)
  const outcome = result.status === 'answered' ? positive ? 'answered' : 'false_answer'
    : refused ? positive ? 'false_refusal' : 'correct_refusal' : 'error'
  const full = positive && row.relevant.every(page => pages.includes(page))
  const missing = row.phrases.filter(phrase =>
    !result.citations.some(c => c.text.trim().replace(/\s+/g, ' ').includes(phrase)))
  return {
    outcome, cited: pages, full_coverage: full, exact_pages: full && row.relevant.length === pages.length,
    all_phrases: positive && missing.length === 0, missing_phrases: missing,
    stats: result.stats, reason: result.reason,
  }
}

export function verdict(score) {
  if (!score) return '待测'
  if (score.outcome !== 'answered') return ({
    error: '执行异常', false_answer: '误答', false_refusal: '误拒', correct_refusal: '正确拒答',
  })[score.outcome] || '待核对'
  if (!score.full_coverage) return '页未齐'
  if (!score.all_phrases) return '缺短语'
  return score.exact_pages ? '完全匹配' : '含额外页'
}
