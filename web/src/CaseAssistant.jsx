import {useEffect,useState} from 'react'
import {Modal} from './shared'
import {departments,specialties,imagingIntent} from './mdt'
import {caseGoal,suggestedTerms,buildConfig,liveEntry,imageGoal,imageChoices,actionNames,fieldSource} from './agentFlow'
import {request} from './client'
import {BlockPicker,FieldPicker} from './Histology.jsx'
import {blockMode} from './histology.js'

export function ReviewPlan(props) {
  const {proposal,kind,recognition}=props
  const [sources,setEntries]=useState(proposal.entries)
  const [goal,setGoal]=useState(proposal.question)
  const [notice,warn]=useState('')
  const entries=sources.map(e=>liveEntry(e,kind,recognition))
  const choices=imageChoices({...props,question:goal,entries})
  function revise(value) {
    const text=value.trim()
    if (/^(?:取消|停止|算了|取消计划)[。！]?$/.test(text)) return props.close()
    if (!text || /sk-[a-z0-9_-]{12,}|确诊|良恶性|治疗方案|诊断|开药|自动分级/i.test(text))
      return warn('请填写脱敏的检查类型或操作。')
    let next=goal
    if (/^(?:只|仅|改为|改成|换成)/.test(text)) next=text
    else next+='。'+text
    if (next.length>300) return warn('合并后超过 300 字，请用「改成…」重新描述。')
    const single=entries.filter(e=>!e.text && !e.blocks)
    if (single.length===1 && /(?:是|确认|这张|这是)?甲状腺超声/.test(text) && !/不|非|可能|疑似|[?？]/.test(text)) {
      setEntries(sources.map((e,i)=>entries[i]===single[0]?{...e,role:'ultrasound',manual:true,pending:false}:e))
      if (!imageGoal(next).previewOnly && !caseGoal(next).measure && next.length<=293) next+='，分割并测量'
    }
    warn('')
    setGoal(next)
  }
  // Discard a pending model recommendation and its authorizations on reassignment.
  const key=JSON.stringify([goal,entries.map(e=>e.role),choices])
  return <ActionReview key={key} {...props} proposal={{...proposal,question:goal,mode:imagingIntent(goal,props.modes)}} entries={entries} choices={choices}
    revise={revise} notice={notice}
    assign={(index,role)=>setEntries(sources.map((row,n)=>n===index?{...row,role,manual:true}:row))}/>
}

function ActionReview({proposal,entries,choices,assign,attachment,modes,close,adjust,start,scopeLabel,recognition,available,revise,notice}) {
  const [edit,write]=useState('')
  const [query,setQuery]=useState(null)
  const [confirmed,confirm]=useState(false)
  const [fallback,allowFallback]=useState(true)
  const [histology,pick]=useState(null)
  const [blocks,setBlocks]=useState(entries.find(e=>e.blocks)?.blocks)
  const {question}=proposal
  const goal=caseGoal(question)
  const {analyze,skipSearch,previewOnly}=imageGoal(question)
  const roles=[...new Set(entries.map(entry=>entry.role).filter(Boolean))]
  const main=entries.find(e=>e.main)
  const pictures=entries.filter(entry=>!entry.text && !entry.blocks)
  const auto=analyze && pictures.length>0 && !goal.measure && choices.length>1 && entries.every(e=>e.role)
  const [advice,suggest]=useState(null)
  const [override,select]=useState('')
  const candidates=choices.join(',')
  useEffect(()=>{
    if (!auto) return
    const controller=new AbortController()
    const options=candidates.split(',')
    request('/assistant/mdt/image-plan',{question,candidates:options},'POST',controller.signal)
      .then(result=>{
        if (!options.includes(result.action)) throw new Error()
        if (!controller.signal.aborted) suggest(result)
      }).catch(()=>{if (!controller.signal.aborted) suggest({action:options[0],via:'本机规则'})})
    return ()=>controller.abort()
  },[auto,candidates,question])
  const explicit=main?.role==='radiology' && modes.includes(proposal.mode)?proposal.mode:''
  const measuring=goal.measure && ['thyroid','box','mri','anatomy'].includes(choices[0])
  const action=override || (auto?advice?.action:explicit || (measuring?choices[0]:'')) || 'vision'
  const thyroid=action==='thyroid'
  const field=!blocks && (action==='fields' || (thyroid && (!available || available.includes('histology')))) &&
    fieldSource(entries,attachment,recognition)
  const box=action==='box'
  const mode=modes.includes(action)?action:''
  const requiresConfirmation=thyroid || !!mode
  const planning=auto && !advice && !override
  const lookup=!skipSearch && (goal.search || (analyze && pictures.length>0))
  const referenceQuery=lookup?query??suggestedTerms(question,roles,thyroid,analyze?action:'',blocks?.qualityOnly):''
  const wrongTarget=goal.measure && !previewOnly && pictures.length>0 && !thyroid && !box && !mode && entries.every(e=>e.role)
  const ready=!edit.trim() && !planning && entries.every(e=>e.role) && (!blocks || blockMode(blocks)) && !wrongTarget && (!requiresConfirmation || confirmed) &&
    (action!=='fields' || histology?.confirmed) && referenceQuery.trim().length!==1
  const config=buildConfig({entries,question,referenceQuery,thyroidMeasure:thyroid && confirmed,
    roleFallback:fallback,mode,confirmed,box,histology:field?histology:null})
  if (box) config.roleFallback=fallback
  if (blocks) {
    config.whole=blocks
    config.blocks=blocks
  }
  const blockLabel=blocks?.qualityOnly?'图块质量检查':blocks?.confirmed?'H&E 图块对照':'图块处理方式待确认'
  const description=pictures.length?actionNames[action]:blocks?blockLabel:'提取报告字段'
  return <Modal title="核对执行计划" close={close}>
    <form className="quick-case" onSubmit={e=>{e.preventDefault();if (ready) start(config)}}>
      <p>{question}</p>
      {entries.some(e=>!e.role && !e.blocks) && <small>有资料尚未分科，请核对所属科室。单张图片可以直接补充检查类型。</small>}
      <div className="quick-change">
        <input aria-label="补充或修改计划" value={edit} maxLength={300} placeholder={pictures.length===1?'例如，是甲状腺超声，继续':'例如，加上指南，或改成只核对尺寸'}
          onChange={e=>write(e.target.value)} onKeyDown={e=>{
            if(e.key==='Enter' && !e.nativeEvent.isComposing) {e.preventDefault();if(edit.trim()) revise(edit)}
          }}/>
        <button type="button" className="link" disabled={!edit.trim()} onClick={()=>revise(edit)}>更新计划</button>
      </div>
      {notice && <small role="alert">{notice}</small>}
      {entries.map((e,index)=>e.blocks?null:<div className="quick-source" key={index}>
        <div>{e.file.name}<small>{e.detail}</small></div>
        <select aria-label={'第 '+(index+1)+' 份资料科室'} value={e.role} onChange={event=>assign(index,event.target.value)}>
          <option value="">请确认科室</option>
          {specialties.filter(k=>e.text || k!=='clinical').map(k=><option key={k} value={k}>{departments[k]}</option>)}
        </select>
      </div>)}
      {auto && <div className="quick-source quick-tool">
        <span>{override?'手动指定':planning?'本机模型正在选择工具…':advice.via+'建议'}</span>
        <select aria-label="影像分析工具" value={planning?'':action} onChange={e=>{
          confirm(false);pick(null);select(e.target.value)
        }}>
          {planning && <option disabled value="">可手动选择</option>}
          {choices.map(k=><option value={k} key={k}>{actionNames[k]}</option>)}
        </select>
      </div>}
      {blocks && <BlockPicker choice={blocks} select={setBlocks}/>}
      {field && available?.includes('histology') &&
        <FieldPicker file={field.file} choice={histology} select={pick} verified/>}
      {field && !available && <small>等待本机病理模型状态，若无法读取请点「调整科室与资料」重新检查。</small>}
      <div className="quick-trace"><b>{planning?'等待工具建议':description}</b>
        {thyroid && histology && <b> · H&amp;E 相似视野检索</b>}
        {blocks && pictures.length>0 && <b> · {blockLabel}</b>}
        {pictures.length>1+(thyroid && histology?1:0) && <small>其余图片仅做预览观察</small>}
        <span>{roles.map(k=>departments[k]).join('、') || '等待分派'} → 报告质控 → {referenceQuery.trim()?'本地文献核对 → ':''}研究草稿</span>
      </div>
      {wrongTarget && <p role="alert">当前资料无法自动确定测量范围。请核对科室。普通图片请先框选目标，多个超声目标请分次处理。</p>}
      {!wrongTarget && !planning && action==='vision' && pictures.length>0 && !previewOnly &&
        <small>本次仅观察预览，不估算尺寸。普通图片可先框选目标，甲状腺超声可在资料类型中明确指定。</small>}
      {requiresConfirmation && <label><input type="checkbox" checked={confirmed} onChange={e=>confirm(e.target.checked)}/>
        {thyroid?'确认是甲状腺超声，分割并测量最多 5 个候选区域':mode==='cxr'?'确认是完整正位胸片':
          mode==='mri'?'确认是同一序列的三维 MRI，按 3 mm 分割':
          mode==='anatomy'?'确认是三维 CT，灰度为 HU':'确认是胸部三维 CT，灰度为 HU'}</label>}
      {(thyroid || box) && <label><input type="checkbox" checked={fallback} onChange={e=>allowFallback(e.target.checked)}/>
        测量失败时允许改为本机预览观察，保留失败提示并暂停导出</label>}
      {scopeLabel && <small>本次会诊及后续补查仅检索「{scopeLabel}」</small>}
      {lookup && blocks?.qualityOnly && thyroid && query===null && !referenceQuery.includes('病理') &&
        <small>图块只做质量检查，默认查找甲状腺超声测量资料。可在下方修改。</small>}
      {lookup && <label>本地文献检索词（清空跳过）<input aria-label="计划检索词" maxLength={120}
        value={referenceQuery} onChange={e=>setQuery(e.target.value)}/></label>}
      <small>请确认资料已脱敏且属于同一病例。全程本机处理，报告需要人工复核。</small>
      <div className="row"><button type="button" className="link" disabled={planning || !!edit.trim()} onClick={()=>adjust(config)}>调整科室与资料</button>
        <button className="primary" disabled={!ready}>确认并执行</button></div>
    </form>
  </Modal>
}

export function FollowAnswer({answer,open}) {
  return <section className="case-reply">
    <small>{answer.number} · 第 {answer.revision} 版　{answer.via}{answer.blocked?' · 暂停导出':''}</small>
    {answer.lines.map((row,i)=><p key={i}>{row.text} {row.refs.map(ref=>'['+ref+']').join(' ')}</p>)}
    {!!answer.evidence.length && answer.focus!=='sources' && <details>
      <summary>核对 {answer.evidence.length} 条病例依据</summary>
      {answer.evidence.map(row=><p key={row.id}>[{row.id}] {row.text}</p>)}
    </details>}
    {answer.papers.map(p=>p.stale?<p key={p.id}>[{p.id}] 原文已失效，请重新检索。</p>:
      <button key={p.id} className="link" onClick={()=>open(p.evidence_id)}>[{p.id}] {p.title} · 第 {p.page} 页</button>)}
  </section>
}
