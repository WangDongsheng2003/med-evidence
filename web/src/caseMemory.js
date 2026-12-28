// Only bounded, descriptive tags are indexed. No names, dates or numeric readings.
const tags = [
  '甲状腺','乳腺','淋巴结','肺部','肝脏','肾脏','纵隔','胸部','腹部','颈部','脑部','骨盆','脊柱',
  '结节','肿块','积液','钙化','囊性','实性','回声','穿刺','切除','活检','免疫组化','增强','磨玻璃',
  '超声','胸片','CT','MRI','TSH','CRP','血常规','血糖','血红蛋白','白细胞','血小板','肌酐'
]

export function caseTags(result) {
  const text=result.evidence.filter(e=>['note','document','previous'].includes(e.tool)).map(e=>e.text).join('\n').toUpperCase()
  return tags.filter(term=>/^[A-Z]+$/.test(term) ? new RegExp('\\b'+term+'\\b').test(text) : text.includes(term))
}

export function metadata(result) {
  const {number,revision,parent}=result.case
  const terms=caseTags(result)
  return {caseNumber:number,revision,parentRoom:parent,room:result.room,terms,
    note:'第 '+revision+' 版 · '+(result.blocked?'暂停导出':'待人工复核'),
    summary:terms.slice(0,5).join(' · ') || '多科会诊'}
}

export function relatedCases(result, tasks) {
  const current=new Set(caseTags(result))
  const matches=[]
  for (const task of tasks) {
    if (task.kind!=='case' || task.caseNumber===result.case.number) continue
    const record=task.history.reduce((a,b)=>a.revision>b.revision?a:b)
    const common=record.terms.filter(t=>current.has(t))
    if (common.length<2) continue
    matches.push({id:task.id,title:task.title,record,common,
      score:common.length/(current.size+record.terms.length-common.length)})
  }
  return matches.sort((a,b)=>b.score-a.score || b.record.time-a.record.time).slice(0,3)
}

function facts(data, names) {
  const rows=new Map()
  function add(label,value) {
    rows.set(label,[...(rows.get(label)||[]),value])
  }
  add('质控状态',data.blocked?'暂停导出':'待人工复核')
  add('会诊问题',data.case.question)
  for (const item of data.case.manifest) add('资料 · '+names[item.role],item.label)
  for (const role of data.roles)
    for (const field of role.fields || []) add(names[role.role]+' · '+field.label,field.value)
  for (const line of data.labs.lines) add('检验对照',line.text)
  for (const line of data.trends) add('影像对照',line.text)
  for (const item of data.case.unresolved) add('待核对',item.title)
  for (const pair of data.assessment?.fusion || [])
    add('资料关联 · '+pair.roles.map(role=>names[role]).join(' ↔ '),pair.label)
  for (const row of data.readings) add(row.prior?'既往影像读数':'影像读数',row.text)
  for (const row of data.warnings) add('质控提示',row)
  if (data.literature) add('文献检索词',data.literature.query)
  return rows
}

export function differences(before,after,names) {
  if (before.case.number!==after.case.number) throw new Error('请选择同一病例。')
  const a=facts(before,names), b=facts(after,names)
  const result=[]
  for (const label of new Set([...a.keys(),...b.keys()])) {
    const previous=a.get(label)?.join('、') || ''
    const current=b.get(label)?.join('、') || ''
    if (previous!==current) result.push({label,previous,current})
  }
  return result
}

export function editableCase(result,inputs) {
  const notes={}, files={}, bundle=[]
  let previousText=''
  const priorReports={}
  for (const {role,tool,text,item,ocr_reviewed} of inputs.sources) {
    if (tool==='note') notes[role]=text
    if (tool==='previous') {
      if (role==='clinical') previousText=text
      else priorReports[role]=text
    }
    if (tool==='document') {
      const file=new File([text],'存档文字'+(item||'')+'.txt',{type:'text/plain'})
      if (item) bundle.push({role,text,file,suggestion:role,detail:ocr_reviewed?'已恢复核对过的 OCR 转录':'已恢复文字',
        ...(ocr_reviewed && {ocrReviewed:true})})
      else files[role]=file
    }
  }
  return {team:inputs.team,automatic:inputs.automatic,notes,files,bundle,previousText,priorReports,role:'',
    question:result.case.question,referenceQuery:result.literature?.query || '',
    needsFiles:inputs.hadImages || inputs.incomplete,
    previousCase:{number:result.case.number,revision:result.case.revision,snapshot:result.snapshot},
    followups:Object.fromEntries(result.roles.map(r=>[r.role,r.followups]))}
}
