import { executePlan, orderSteps, tools } from './assistantPlan.js'

const scopes = {
  thyroid:['segment','measure','vision','box','box_measure'], image:['vision','box','box_measure'],
  document:['read','passages'], report:['read','report','passages'],
}
const research = ['search','refine']

// Scope only size-method requests. A general introduction mentioning the
// organ is not enough, even when both model passes find the topic related.
function measurementQuery(kind,question,boxTask,modality) {
  if (/钙化|回声|血流|分级|穿刺|随访|弹性|病理/.test(question)) return ''
  if (!/测量|长径|短径|长短径|最大径|量大小/.test(question)) return ''
  if (kind!=='thyroid' && !/甲状腺/.test(question)) {
    if (!boxTask) return ''
    return [modality?.label,'长径 短径 测量 最大径'].filter(Boolean).join(' ')
  }
  return '长径 短径 测量 最大径'
}

function methodPassages(result) {
  const hits = result.hits.filter(({snippet})=>{
    const text = snippet.replace(/\s/g,'')
    return /测量|量取|测得/.test(text) &&
      /前后径|左右径|上下径|长径|短径|最大径|长轴|短轴|径线|测量方法|测量时/.test(text)
  })
  return {...result,hits,message:hits.length ? result.message : '未找到具体测量方法，未选作依据。'}
}

export function isJoint(kind, steps) {
  return steps.includes('search') && steps.some(id=>scopes[kind]?.includes(id) && id!=='read')
}

function observations(values,methodOnly,source) {
  const rows = []
  for (const tool of ['box_measure','box','measure','vision','passages','report','segment']) {
    if (tool==='box' && values.box_measure) continue
    if (tool === 'segment' && (values.measure || values.vision)) continue
    const message = values[tool]?.message
    if (!message) continue
    const lines = message.split('\n')
    if (methodOnly && tool==='box_measure') {
      rows.push({tool,text:[source,lines[0]].filter(Boolean).join(' · ')})
      continue
    }
    const facts = tool === 'measure' ? lines.slice(1,3).map(line => lines[0]+'，'+line)
      : tool==='box_measure' ? lines.slice(0,2) : lines
    for (const text of facts) {
      if (text.trim() && text.length<=500) rows.push({tool,text})
    }
  }
  return rows.slice(0,8)
}

const fit = {related:'主题相符',mismatch:'对象或方法不一致',unsure:'适用范围待核'}
const support = {relevant:'有相关背景',weak:'关联不足',unsure:'依据待核'}

function reconcile(subject, result, findings, hits) {
  const finding = findings[result?.finding]
  if (result?.state === 'stale') return {note:'原文已变化，需重新检索。'}
  if (!finding || !Number.isInteger(result.finding)) throw new Error('invalid finding')
  const first = subject+' · '+tools[finding.tool].label+'　'+finding.text
  if (result.state === 'unrelated') return {note:'未选出相关文献，仅保留工具结果。',trace:[first]}
  const hit = hits[result.reference]
  if (result.state !== 'reviewed' || !Number.isInteger(result.reference) || !hit ||
      !Object.hasOwn(fit,result.applicability) || !Object.hasOwn(support,result.relevance))
    throw new Error('invalid review')
  const label = '['+(result.reference+1)+'] 第 '+hit.page+' 页'
  const trace = [first,'文献检索 · 候选 '+label+'　'+hit.snippet,
    subject+'复核 · '+fit[result.applicability]+'　文献复核 · '+support[result.relevance]]
  const ok = result.applicability==='related' && result.relevance==='relevant'
  return {trace, hit:ok ? hit : null, finding,
    note:ok ? '候选 '+label+' 可作背景参考，请核对原文。' : '两方未共同确认关联，暂不引用该文献。'}
}

// Isolate the data each branch can see, including cached results on retry.
export async function collaborate(options, review, phase) {
  const {kind,question,steps,run,signal,update,previous={}} = options
  const approved = orderSteps(kind,steps.filter(id=>id!=='refine'))
  if (!isJoint(kind,approved)) throw new Error('需要同时指定资料分析与文献检索。')
  const subject = kind==='thyroid' ? '超声测量' : kind==='image' ? '影像工具' : '文档解析'
  const boxTask = approved.includes('box')
  const report = boxTask ? 'box_draft' : 'draft'
  const reading = boxTask ? 'box_measure' : 'measure'
  const focus = measurementQuery(kind,question,boxTask,previous.route?.axes?.modality)
  const trace = [subject+' · '+approved.filter(id=>scopes[kind].includes(id)).map(id=>tools[id].label).join('、'),
    '文献检索 · 本机知识库']
  const branch = allowed => executePlan({...options,
    steps:approved.filter(id=>allowed.includes(id)),
    previous:Object.fromEntries(allowed.filter(id=>previous[id]).map(id=>[id,previous[id]])),
    run:async (id,context)=>{
      if (!allowed.includes(id)) throw new Error('该角色无权调用此工具。')
      if (focus && research.includes(id)) {
        const result = await run(id,id==='refine' ? {...context,focus} : context)
        return methodPassages(result)
      }
      return run(id,context)
    },
  })
  phase('分工处理')
  const [primary,library] = await Promise.all([branch(scopes[kind]),branch(research)])
  signal.throwIfAborted()
  const values = {...primary.values,...library.values}
  const errors = {...primary.errors,...library.errors}
  const modality = previous.route?.axes?.modality
  const source = kind==='thyroid' ? '甲状腺超声（手动选择）' :
    modality?.label ? modality.label+'（模型候选）' : '影像类型未确认'
  const findings = observations(primary.values,!!focus,source)
  const hits = (values.refine || values.search)?.hits || []
  if (values.refine || errors.refine) trace.push(focus ?
    '首轮缺少测量方法，已按「'+focus+'」补查一次' : '首次检索未命中，已补查一次')
  const facts = values[reading]?.facts
  const warnings = []
  if (facts?.touches_edge) warnings.push('轮廓触边，请调整选区。')
  if (facts?.components>1) warnings.push('存在多个区域，请核对目标。')
  if (facts?.measurement?.unit==='px') warnings.push('未标定，仅记录像素。')
  let decision
  if (!findings.length || Object.keys(primary.errors).length) {
    decision = {note:'资料分析不完整，未进行交叉复核。'}
  } else if (!hits.length) {
    decision = {note:'缺少可核对的原文，未进行交叉复核。'}
  } else {
    phase('交叉复核')
    try {
      const result = await review({kind,question,findings,
        references:hits.map(({evidence_id,page,snippet})=>({evidence_id,page,snippet}))})
      signal.throwIfAborted()
      decision = reconcile(subject,result,findings,hits)
    } catch {
      signal.throwIfAborted()
      decision = {note:'交叉复核未完成，保留原始结果，暂不引用文献。'}
    }
  }
  trace.push(...(decision.trace || []))
  const quality = [...warnings,decision.note].join('')
  let summary = [!approved.includes(report) && decision.finding?.text,quality].filter(Boolean).join('\n')
  if (approved.includes(report)) {
    if (!facts?.measurement) {
      errors[report] = '缺少有效测量，未生成草稿。'
      update(report,'跳过',null,errors[report],'guard')
    } else {
      phase('整理草稿')
      update(report,'执行中',null,null,'guard')
      try {
        const draft = await run(report,{[reading]:values[reading],reviewed:true,search:{hits:decision.hit ? [decision.hit] : []}})
        signal.throwIfAborted()
        if (boxTask) summary = decision.note
        if (decision.hit && !draft.refs?.some(r=>r.id===decision.hit.evidence_id)) {
          summary = (boxTask ? '' : warnings.join(''))+'原文回读失败，未附上文献。'
        }
        values[report] = {...draft,message:draft.message+'\n'+summary}
        update(report,'完成',values[report],null,'guard')
        summary = ''
      } catch (err) {
        signal.throwIfAborted()
        errors[report] = err.message || '草稿生成失败。'
        update(report,'失败',null,errors[report],'guard')
      }
    }
  }
  return {values,errors,trace,summary}
}
