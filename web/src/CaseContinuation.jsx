import {ClipboardList, ArrowRight, X} from 'lucide-react'
import {departments} from './mdt.js'

export function CaseContinuation({plan,data,disabled,editing,permit,canAdd,update,send,cancel,run,review}) {
  const {work,kind}=plan
  const number=data.case.number
  const revision=data.case.revision
  const attach=work?.steps.includes('append')
  const lookup=work?.steps.includes('search')
  const locked=kind==='blocked' || kind==='image' || !permit || (attach && !canAdd)
  const title=locked?'复查资料':kind==='ask'?'需要确认':'下一步计划'
  const invalid=lookup && (work.query.trim().length<2 || /sk-[a-z0-9_-]{12,}/i.test(work.query))
  const hasImage=data.evidence.some(e=>!['document','note','previous'].includes(e.tool))
  return <section className="case-continuation" aria-label="会诊后续计划">
    <header><b><ClipboardList size={17}/>{title}</b><small>{number} · 第 {revision} 版</small></header>
    {locked?<p>{kind==='image' || kind==='blocked'?plan.message:
      '当前资料需要重新确认或已达到附件上限。请先核对原件。'}</p>:<>
      {plan.via && <small>{plan.via}建议，请确认是否符合你的意图。</small>}
      {kind==='ask' && <p>{plan.message}</p>}
      {plan.labels && <ol>{work.steps.map((key,i)=>
        <li key={key}><span>{plan.labels[i]}{key==='append' && work.role?' · '+departments[work.role]:''}</span>
          <button type="button" className="link" aria-label={'移除'+plan.labels[i]} disabled={disabled || editing}
            onClick={()=>send('取消'+plan.labels[i])}><X size={14}/></button></li>
      )}</ol>}
      {lookup && <label>本地检索词
        <input aria-label="后续检索词" disabled={disabled} value={work.query} maxLength={120}
          onChange={e=>update({...plan,work:{...work,query:e.target.value}})} placeholder="请填写主题词，至少两个字"/>
      </label>}
      {kind==='plan' && <small>{hasImage?'沿用已完成的影像读数，不重新分析原图。':''}
        质控后生成第 {revision+1} 版，保留当前记录。{data.assessment.bindings?.length>0?'上版人工关联不自动沿用。':''}</small>}
      {plan.suggestions?.length>0 && <div className="case-choices">{plan.suggestions.map(q=>
        <button className="secondary" type="button" key={q} disabled={disabled || editing} onClick={()=>send(q)}>{q}</button>)}</div>}
    </>}
    <footer>
      <button type="button" className="link" disabled={disabled} onClick={cancel}>{work?'取消计划':'暂不处理'}</button>
      {locked?<button type="button" className="secondary" disabled={disabled || editing} onClick={review}>核对资料与工具</button>:
        kind==='plan' && <button type="button" className="primary" disabled={disabled || editing || invalid}
          onClick={()=>run(work)}>{attach?'添加原文并核对':'确认执行'}<ArrowRight size={16}/></button>}
    </footer>
  </section>
}
