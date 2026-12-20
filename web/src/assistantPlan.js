// Capabilities are explicit. File names, OCR text and model responses cannot register tools.
export const tools = Object.freeze({
  answer: {label:'文献问答', kinds:['none']},
  read: {label:'读取文字', kinds:['document','report']},
  passages: {label:'定位原句', kinds:['document','report'], needs:['read']},
  report: {label:'提取并核对字段', kinds:['report'], needs:['read']},
  segment: {label:'分割候选区域', kinds:['thyroid']},
  measure: {label:'测量与特征', kinds:['thyroid'], needs:['segment']},
  search: {label:'检索知识库', kinds:['none','document','report','image','thyroid']},
  vision: {label:'看图问答', kinds:['image','thyroid']},
})

export function orderSteps(kind, targets) {
  const steps = []
  function add(id) {
    if (!Object.hasOwn(tools, id) || !tools[id].kinds.includes(kind)) {
      throw new Error('当前资料不支持该工具。')
    }
    if (steps.includes(id)) return
    tools[id].needs?.forEach(add)
    steps.push(id)
  }
  targets.forEach(add)
  return steps
}

export function planTask(kind, question, cached = {}, suggested = null) {
  const q = question.replace(/\s/g,'')
  if (!q) return []
  if (/确诊|良恶性|诊断一下|开药|治疗方案|判断.*恶性|自动分级/.test(q))
    throw new Error('仅支持资料整理、影像观察和原文核对。请改为描述或检索任务。')
  const noSearch = /(?:别|不要|不用|无需|不必|不)(?:再)?(?:查|搜|检索|参考|找)/.test(q)
  const lookup = !noSearch && /指南|文献|依据|知识库|检索|查找(?!文中)|查阅|查一下|搜一下/.test(q)
  const onlySearch = !noSearch && /(?:只|仅)(?:需|要)?(?:查|搜|检索|找)/.test(q) && !/原句|文中|附件/.test(q)
  const noMask = /(?:别|不要|不用|无需|不必|不)(?:再|重新|自动)?分割|仅用现有掩膜/.test(q)
  const measure = /测量|量一下|测一下|量一量|多大|大小|面积|长短径|提取.*特征|灰度均值/.test(q)
    && !/(?:不要|不用|无需|不必|不)测/.test(q)
  const segment = !noMask && /分割|勾画/.test(q)
  const describe = /描述|看图|解释|画面|观察|图中|分析|解读|总结/.test(q)
  if (onlySearch) return ['search']
  if (/^(不要|不用|无需|不必|别|不)(再|重新|自动)?分割[。！]?$/.test(q))
    throw new Error('未安排分割。请补充需要执行的任务。')
  if (kind === 'none') {
    if (!lookup && /这张|这幅|图中|图片里|这份报告|帮我分割/.test(q))
      throw new Error('请先添加要处理的图片或报告。')
    return [lookup && /检索|查找|搜一下|查阅/.test(q) ? 'search' : 'answer']
  }
  if (kind === 'document' || kind === 'report') {
    if (/两次|两份|上次报告|复查对比/.test(q)) throw new Error('请在「报告工具」导入两份报告，人工核对并配对。')
    if (kind === 'document' && /核对字段|报告缺|提取结节/.test(q))
      throw new Error('如为甲状腺超声报告，请先选择对应的资料类型。')
    const searchLibrary = lookup && (!/附件|原句|文中/.test(q) || /知识库|相关指南|相关文献/.test(q))
    return orderSteps(kind, [kind === 'report' ? 'report' : 'passages', ...(searchLibrary ? ['search'] : [])])
  }
  const targets = []
  if (suggested) {
    if (kind !== 'thyroid' || !Array.isArray(suggested.tools) || !suggested.tools.length ||
      suggested.tools.some(t => !['measure','features','segment','search'].includes(t)))
      throw new Error('模型计划无效，请使用默认计划。')
    if (suggested.tools.some(t => t === 'measure' || t === 'features')) targets.push('measure')
    else if (suggested.tools.includes('segment')) targets.push('segment')
  } else if (measure || segment) {
    if (kind !== 'thyroid') throw new Error('通用看图不提供测量。仅在确认是甲状腺超声时，才可切换资料类型并分割。')
    targets.push(measure ? 'measure' : 'segment')
  }
  if ((noMask || suggested?.requires_mask) && targets.length && !cached.segment)
    throw new Error('测量需要已有掩膜。请在「超声原图」导入对应掩膜或允许分割。')
  if (lookup || (!noSearch && suggested?.tools.includes('search'))) targets.push('search')
  if ((!targets.length || describe) && !/(?:不要|无需|不用|不)看图/.test(q)) targets.push('vision')
  return orderSteps(kind, targets)
}

export function answerText(answer) {
  const normalized = answer.normalize('NFKC').trim().replace(/^(?:\[\d+\]\s*)+/,'')
  if (/^(?:参考文献|references\b|\[?\d{1,3}[\]】.、]\s*[A-Z][a-zA-Z -]{2,})/i.test(normalized) ||
      /\[J\][.,，。 ]/i.test(normalized)) {
    return '回答中疑似混入参考文献条目，请点击引用核对正文，或缩小检索范围后重试。\n\n候选摘录\n' + answer
  }
  return answer
}

// Results stay scoped to a single attachment. Retry only failed or skipped steps.
export async function executePlan({kind, steps, run, signal, update, previous = {}}) {
  const ordered = orderSteps(kind, steps)
  const values = {}
  const errors = {}
  for (const id of ordered) {
    signal.throwIfAborted()
    if (Object.hasOwn(previous, id)) {
      values[id] = previous[id]
      update(id, '复用', values[id])
      continue
    }
    if (tools[id].needs?.some(dep => !Object.hasOwn(values, dep))) {
      errors[id] = '前置步骤未完成'
      update(id, '跳过', null, errors[id])
      continue
    }
    update(id, '执行中')
    try {
      const value = await run(id, values)
      signal.throwIfAborted()
      values[id] = value
      update(id, '完成', value)
    } catch (err) {
      signal.throwIfAborted()
      errors[id] = err.message || '执行失败'
      update(id, '失败', null, errors[id])
    }
  }
  return {values, errors}
}

export function findPassages(text, question) {
  const terms = question.toLowerCase().match(/[a-z0-9.-]{2,}|[\u3400-\u9fff]{2,}/g) || []
  const keys = new Set(terms.flatMap(term => /^[a-z0-9.-]/.test(term) ? [term] :
    Array.from({length:term.length-1}, (_,i) => term.slice(i,i+2))))
  const rows = text.split(/\r?\n/).flatMap((line, i) =>
    (line.match(/[^。！？]{1,260}[。！？]?/gu) || []).map(quote => ({line:i+1,quote:quote.trim()})))
  return rows.map(row => ({...row, score:[...keys].filter(k => row.quote.toLowerCase().includes(k)).length}))
    .filter(r => r.score).sort((a,b) => b.score - a.score).slice(0,4)
}
