// Capabilities are explicit. File names, OCR text and model responses cannot register tools.
import registry from '../../med_evidence/capabilities.json' with { type:'json' }
export const tools = Object.freeze(registry)

export function orderSteps(kind, targets) {
  const steps = []
  function add(id) {
    if (!Object.hasOwn(tools, id) || tools[id].mdt || !tools[id].kinds.includes(kind)) {
      throw new Error('当前资料不支持该工具。')
    }
    if (steps.includes(id)) return
    tools[id].needs?.forEach(add)
    steps.push(id)
  }
  targets.forEach(add)
  if (steps.includes('box') && steps.includes('segment')) throw new Error('一次只使用一种分割方式。')
  return steps
}

export function planTask(kind, question, cached = {}, suggested = null) {
  const q = question.replace(/\s/g,'')
  if (!q) return []
  if (/sk-[a-z0-9_-]{12,}/i.test(q)) throw new Error('请勿在问题中填写密钥。')
  if (/确诊|良恶性|诊断一下|开药|治疗方案|判断.*恶性|自动分级/.test(q))
    throw new Error('仅支持资料整理、影像观察和原文核对。请改为描述或检索任务。')
  const noSearch = /(?:别|不要|不用|无需|不必|不)(?:再)?(?:查|搜|检索|参考|找)/.test(q)
  const joint = kind !== 'none' && /协同分析|协作复核|联合复核/.test(q)
  const lookup = !noSearch && (joint || /指南|文献|依据|知识库|检索|查找(?!文中)|查阅|查一下|搜一下/.test(q))
  const onlySearch = !noSearch && /(?:只|仅)(?:需|要)?(?:查|搜|检索|找)/.test(q) && !/原句|文中|附件/.test(q)
  const noMask = /(?:别|不要|不用|无需|不必|不)(?:再|重新|自动)?(?:框选|通用)?分割|仅用现有掩膜/.test(q)
  const noMeasure = /(?:不要|不用|无需|不必|不|别)(?:再)?测/.test(q)
  const measure = !noMeasure && /测量|量一下|测一下|量一量|多大|大小|面积|尺寸|长短径|长径|短径|提取.*特征|灰度均值|高宽比/.test(q)
  const segment = !noMask && /分割|勾画|圈出来|圈出|勾勒轮廓/.test(q) && !/不要圈|不用圈/.test(q)
  const describe = /描述|看图|解释|画面|观察(?!草稿|记录)|图中|分析|解读|总结/.test(q) || (joint && !measure)
  if (onlySearch) return ['search']
  if (['image','thyroid','study'].includes(kind) && !measure && !segment &&
      /识别.*(模态|影像类型|部位|视图)|什么(模态|影像类型)|什么类型的(影像|图片)|是(不是)?(超声|CT|MRI|X光)/i.test(q))
    return ['route']
  if (kind==='study') {
    if (measure || segment || /生成报告/.test(q))
      throw new Error('请在智能助手中选择单层并框选目标，再点「框选分割并测量」。整套序列分析请用 MDT 会诊。')
    const targets = []
    if (/质量|检查|间距|缺层|层厚|异常层/.test(q)) targets.push('quality')
    if (/多层|多张|拼图|组图|对照|九宫格/.test(q)) targets.push('montage')
    else if (/预览|第\d+|显示|渲染/.test(q)) targets.push('slice')
    if (lookup) targets.push('search')
    if (describe) targets.push('vision')
    return orderSteps(kind,targets.length ? targets : ['series'])
  }
  if (/^(不要|不用|无需|不必|别|不)(再|重新|自动)?分割[。！]?$/.test(q))
    throw new Error('未安排分割。请补充需要执行的任务。')
  if (kind === 'none') {
    if (!lookup && /这张|这幅|图中|图片里|这份报告|帮我分割/.test(q))
      throw new Error('请先添加要处理的图片或报告。')
    const wantsAnswer = /解释|回答|总结|如何|什么|为什么|怎么|区别|定义/.test(q)
    return [lookup && !wantsAnswer && /检索|查找|搜一下|查阅/.test(q) ? 'search' : 'answer']
  }
  if (kind === 'document' || kind === 'report') {
    if (/两次|两份|上次报告|复查对比/.test(q)) throw new Error('请在「报告工具」导入两份报告，人工核对并配对。')
    if (kind === 'document' && /核对字段|报告缺|提取结节/.test(q))
      throw new Error('如为甲状腺超声报告，请先选择对应的资料类型。')
    const searchLibrary = lookup && (joint || !/附件|原句|文中/.test(q) || /知识库|相关指南|相关文献/.test(q))
    return orderSteps(kind, [kind === 'report' ? 'report' : 'passages', ...(searchLibrary ? ['search'] : [])])
  }
  const draft = /草稿|观察记录|观察报告|(?:生成|撰写|整理|输出|写一份|出一份|写个|出个).{0,8}报告/.test(q) &&
    !/(?:不要|不必|不用|无需|别|不)(?:生成|写|出)?(?:影像|观察|结构化)*(?:报告|草稿|观察记录)/.test(q)
  if (draft && noMeasure) throw new Error('观察草稿需要测量结果，本轮已排除测量。')
  const boxGoal = /框选分割|通用分割|按框|选区分割|框选结果|框选掩膜/.test(q)
  const previousBox = cached.box && !cached.segment && !segment && !/专用|专科/.test(q)
  const useBox = boxGoal || (segment && /框选/.test(q)) || previousBox ||
    (kind==='image' && (segment || cached.roi))
  if (useBox && (segment || measure || draft)) {
    if (noMask && !cached.box) throw new Error('尚无框选掩膜，本轮已排除分割。')
    if (!segment && !cached.box && !cached.roi) throw new Error('尚无框选掩膜，请先框选目标并执行分割。')
    return orderSteps(kind,[measure || draft ? 'box_measure' : 'box', ...(lookup ? ['search'] : []),
      ...(draft ? ['box_draft'] : [])])
  }
  if (draft && kind !== 'thyroid') throw new Error('请先框选目标生成影像观察草稿。甲状腺超声可选择专用流程。')
  if (noMask && /框选分割|通用分割/.test(q) && !lookup && !describe)
    throw new Error('未安排分割。请补充需要执行的任务。')
  const targets = []
  if (suggested) {
    if (kind !== 'thyroid' || !Array.isArray(suggested.tools) || !suggested.tools.length ||
      suggested.tools.some(t => !['measure','features','segment','search'].includes(t)))
      throw new Error('模型计划无效，请使用默认计划。')
    if (suggested.tools.some(t => t === 'measure' || t === 'features')) targets.push('measure')
    else if (suggested.tools.includes('segment')) targets.push('segment')
  } else if (measure || segment) {
    if (kind !== 'thyroid') throw new Error('通用看图需要先框选目标，再执行「框选分割并测量大小」。')
    targets.push(measure ? 'measure' : 'segment')
  }
  if (draft) targets.push('draft')
  if ((noMask || suggested?.requires_mask) && targets.length && !cached.segment)
    throw new Error('测量需要已有掩膜。请在「超声原图」导入对应掩膜或允许分割。')
  if (lookup || (!noSearch && suggested?.tools.includes('search'))) targets.push('search')
  if ((!targets.length || describe) && !/(?:不要|无需|不用|不)看图/.test(q)) targets.push('vision')
  return orderSteps(kind, [...targets.filter(t => t !== 'draft'), ...(draft ? ['draft'] : [])])
}

// The model selects goals. Explicit constraints and attachment capabilities win.
export function routedSteps(kind, question, cached, intent, hasMedicalContext=false) {
  const base = planTask(kind,question,cached)
  const q = question.replace(/\s/g,'')
  if (kind==='study' && base.at(-1)==='series' && ['quality','slice','montage','vision'].includes(intent))
    return orderSteps(kind,[intent])
  if (!base.length || base[0] === 'search' && base.length === 1) return base
  if (kind === 'none') {
    const greeting = /^(?:你好呀?|您好|哈[喽啰]|早上好|晚上好|谢谢|再见|hello|hi|hey)[!！。？?~～]*$/i.test(q)
    if (greeting) return ['chat']
    if (hasMedicalContext && /^(那|它|这|还有|为什么|是否|如何|怎么|请?继续|再说)/.test(q)) return base
    if (intent === 'attach' && !/如何|怎么|什么|指南|文献|知识库/.test(q))
      throw new Error('请先添加需要处理的脱敏图片。')
    if (/医学|指南|文献|知识库|甲状腺|结节|超声|影像|测量|像素|药物|症状|回声|ti.?rads/i.test(q)) return base
    if (intent === 'chat' || (!intent && /^(你是谁|你能做什么|你可以做什么|介绍一下自己|讲个笑话)[？?。!！]*$/.test(q))) return ['chat']
    if (intent === 'search' && !/不要|不用|无需|别/.test(q)) return ['search']
    return base
  }
  if (kind==='image' && cached.roi && ['box_measure','box_draft'].includes(intent) &&
      base.length===1 && base[0]==='vision' && !/不要|别|无需|不用|不必|仅|只|不分割|不测|不生成/.test(q) &&
      /量量|多宽|多长|记录|报告|尺寸|读数|径线/.test(q))
    return orderSteps(kind,[intent])
  if (kind !== 'thyroid' || !['draft','measure','segment'].includes(intent) ||
      /不要|别|无需|不用|不必|仅|只|不分割|不测/.test(q) ||
      base.some(k => ['draft','measure','segment','box'].includes(k))) return base
  const extra = base.filter(k=>k==='search' || (k==='vision' && /描述|观察|看图|分析/.test(q)))
  return orderSteps(kind,[...extra,intent])
}

export function answerText(answer) {
  const normalized = answer.normalize('NFKC').trim().replace(/^(?:\[\d+\]\s*)+/,'')
  if (/^(?:参考文献|references\b|\[?\d{1,3}[\]】.、]\s*[A-Z][a-zA-Z -]{2,})/i.test(normalized) ||
      /\[J\][.,，。 ]/i.test(normalized)) {
    return '回答中疑似混入参考文献条目，请点击引用核对正文，或缩小检索范围后重试。\n\n候选摘录\n' + answer
  }
  return answer
}

// The browser applies a second allowlist before touching any file or model.
export async function executePlan({kind, question, steps, run, signal, update, previous = {}, decide}) {
  const approved = orderSteps(kind, steps.filter(k => k !== 'refine'))
  const values = {}, errors = {}, observations = []
  const pending = new Set(approved)
  let canSchedule=!!decide
  const result = (id, state, value, error, via) => {
    if (value) values[id] = value
    else errors[id] = error
    pending.delete(id)
    const empty = value?.hits?.length === 0
    if (id === 'search' && empty) pending.add('refine')
    observations.push({name:id, state:value ? (empty ? 'empty' : 'ok') : state === '跳过' ? 'skipped' : 'failed',
      count:value?.hits?.length, clipped:!!value?.facts?.touches_edge})
    update(id,state,value,error,via)
  }
  while (pending.size) {
    signal.throwIfAborted()
    const blocked = [...pending].find(id => tools[id].needs?.some(dep => errors[dep]))
    if (blocked) {
      result(blocked,'跳过',null,'前置步骤未完成','guard')
      continue
    }
    const ready = [...pending].filter(id => (tools[id].needs || []).every(dep => values[dep]) &&
      (!['draft','box_draft'].includes(id) || pending.size === 1) &&
      (id !== 'vision' || (!pending.has('measure') && !pending.has('segment'))))
    if (!ready.length) throw new Error('工具依赖不完整，请重新输入任务。')
    const reused = ready.find(id => previous[id])
    if (reused) {
      result(reused,'复用',previous[reused],null,'cache')
      continue
    }
    let id = pending.has('refine') ? 'refine' : ready[0]
    // Empty retrieval has exactly one permitted retry. Keep the shared model
    // slot free for the concurrent image branch.
    let via = id==='refine' ? 'replan' : 'rule'
    if (id!=='refine' && canSchedule && ready.length > 1) {
      via = 'fallback'
      try {
        const call = await decide({kind,question,approved,observations})
        if (call?.action === 'call' && ready.includes(call.name)) {
          id = call.name
          via = call.via
        }
      } catch { signal.throwIfAborted() }
      if (via==='fallback') canSchedule=false
    }
    signal.throwIfAborted()
    update(id,'执行中',null,null,via)
    try {
      const value = await run(id,values)
      signal.throwIfAborted()
      if (value==null) throw new Error('工具未返回有效结果。')
      result(id,'完成',value,null,via)
    } catch (err) {
      signal.throwIfAborted()
      result(id,'失败',null,err.message || '执行失败',via)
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
