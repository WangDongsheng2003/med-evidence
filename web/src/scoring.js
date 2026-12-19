// Score only local source IDs and text. Never send the expected pages to a model.
export function scoreAnswer(row, result, documents) {
  const sources = new Map(Object.entries(documents).map(([name, hash]) => [hash, name]))
  const pages = [...new Set(result.citations.map(c => sources.get(c.sha256) + '#' + c.page))]
  const positive = row.relevant.length > 0
  const refused = result.status === 'abstained' &&
    ['insufficient_evidence', 'no_hits', 'weak_overlap', 'unsupported_intent',
      'missing_focus', 'missing_value', 'partial_evidence', 'missing_attribute', 'missing_relation'].includes(result.reason)
  const outcome = result.status === 'answered' ? positive ? 'answered' : 'false_answer'
    : refused ? positive ? 'false_refusal' : 'correct_refusal' : 'error'
  const full = positive && row.relevant.every(page => pages.includes(page))
  const missing = row.phrases.filter(phrase =>
    !result.citations.some(c => c.text.trim().replace(/\s+/g, ' ').includes(phrase)))
  return {
    outcome, cited: pages, full_coverage: full, exact_pages: full && row.relevant.length === pages.length,
    all_phrases: positive && missing.length === 0, missing_phrases: missing,
    anchorsMatched: row.anchors && Object.entries(row.anchors).every(([page, phrase]) =>
      result.citations.some(c => sources.get(c.sha256) + '#' + c.page === page &&
        c.text.trim().replace(/\s+/g, ' ').includes(phrase))),
    stats: result.stats, reason: result.reason,
  }
}

export function routeComparison(row, name) {
  const current = row.scores[name], baseline = row.baseline[name]
  const control = current.split_only
  const matched = (score, phase) => {
    const targets = score.coverage?.[phase]?.matched || score.matched || []
    return row.relevant.every(key => targets.includes(key))
  }
  const complete = score => row.anchors ? matched(score, 'primary') : !!score.full_coverage
  const retrieved = (score, pages) => row.anchors ? matched(score, 'retrieved')
    : row.relevant.every(key => pages.includes(key))
  return {
    originalHits: retrieved(baseline, (row.original_ranked || row.ranked)[name]),
    routedHits: retrieved(current, row.ranked[name]),
    before: complete(baseline), routed: control && complete(control), final: complete(current),
  }
}

export function partTotals(rows, name) {
  const scores = rows.map(row => row.scores[name])
  const positive = rows.filter(row => row.relevant.length)
  const complete = score => score.coverage ? score.coverage.primary.matched.length : null
  const count = get => positive.filter(row => {
    const score = get(row)
    return row.anchors ? complete(score) === row.relevant.length : score.full_coverage
  }).length
  return {
    total: positive.length,
    before: count(row => row.baseline[name]),
    final: count(row => row.scores[name]),
    lookups: scores.reduce((sum, s) => sum + s.lookups, 0),
    calls: scores.reduce((sum, s) => sum + s.model_calls, 0),
    retries: scores.reduce((sum, s) => sum + Math.max(0, s.model_calls - 1), 0),
  }
}

export function coverageCounts(rows, name) {
  const labeled = rows.filter(row => row.anchors && row.scores[name].coverage)
  const counts = { total: labeled.length, retrieved: 0, first: 0, selected: 0, primary: 0,
    evidence: 0, hits: { retrieved: 0, first: 0, selected: 0, primary: 0 } }
  for (const row of labeled) {
    const coverage = row.scores[name].coverage
    counts.evidence += row.relevant.length
    for (const stage of ['retrieved', 'first', 'selected', 'primary']) {
      counts.hits[stage] += coverage[stage].matched.length
      if (row.relevant.every(key => coverage[stage].matched.includes(key))) counts[stage]++
    }
  }
  return counts
}

export function verdict(score, row) {
  if (!score) return '待测'
  if (score.outcome !== 'answered') return ({
    error: '执行异常', false_answer: '误答', false_refusal: '误拒', correct_refusal: '正确拒答',
  })[score.outcome] || '待核对'
  if (!score.full_coverage) return '页未齐'
  const matched = score.coverage?.primary.matched || score.matched
  if (score.anchorsMatched === false || (matched && row &&
      !row.relevant.every(key => matched.includes(key)))) return '缺原文'
  if (!score.all_phrases) return '缺短语'
  return score.exact_pages ? '完全匹配' : '含额外页'
}

export function refusalReason(reason) {
  return ({
    missing_focus: '检索结果与主题相关，但没有覆盖问题中的一段关键信息。请核对文献范围，或用原文里的术语提问。',
    missing_value: '没有找到能核对的具体值。请检查资料是否只列出了字段名。',
    missing_attribute: '原文未提供可核对的字段值。请确认资料是否写明了所问属性的具体内容。',
    missing_relation: '没有找到能同时说明谁做了什么、涉及哪个对象的原文。请核对署名或出处。',
    unsupported_intent: '现有片段没有说明你询问的操作或服务。',
    weak_overlap: '问题和原文的共同用词不足，请尝试文献中的关键词。',
    insufficient_evidence: '模型没有选出足够的依据。',
    no_hits: '在当前范围内没有检索到相关片段。',
    generation_error: '模型生成失败或输出未完成，未计作拒答。',
    output_limit: '模型输出达到长度上限，未使用不完整的结果。',
    invalid_response: '模型返回的格式无效。',
    invalid_citation: '模型返回了无效的证据编号。',
    partial_evidence: '有子问题缺少可核对的依据，建议拆开提问。',
    weak_follow_up: '引文无法同时支持上文条件和追问。',
  })[reason]
}

export function foldedReference(row) {
  return Object.values(row.scores).some(score => score.supplementary?.some(item =>
    item.sources.some(name => row.relevant.includes(name + '#' + item.page))))
}

export function baselineChange(rows, method) {
  const previous = rows.filter(row => row.baseline?.[method]?.outcome === 'error')
  return {
    errors: previous.length,
    resolved: previous.filter(row => row.scores[method].outcome !== 'error').length,
    newWrong: rows.filter(row => row.baseline?.[method] &&
      row.baseline[method].outcome !== 'false_answer' && row.scores[method].outcome === 'false_answer').length,
  }
}

export function holdoutCounts(rows, method, group) {
  const subset = rows.filter(row => row.validation_group === group)
  const passed = subset.filter(row => {
    const score = row.scores[method]
    if (!row.relevant.length) return score.outcome === 'correct_refusal'
    const matched = score.coverage?.primary?.matched || []
    return score.outcome === 'answered' && row.relevant.every(page => matched.includes(page))
  })
  return { passed: passed.length, total: subset.length }
}

export function counts(rows, method) {
  const outcomes = rows.map(row => row.scores[method].outcome)
  const count = name => outcomes.filter(value => value === name).length
  const positives = rows.filter(row => row.relevant.length).length
  return {
    positives, negatives: rows.length - positives,
    rejected: count('correct_refusal'), missed: count('false_refusal'),
    errors: count('error'), wrong: count('false_answer'),
    skipped: rows.filter(row => row.scores[method].model_called === false).length,
  }
}
