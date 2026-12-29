import {useEffect, useRef, useState} from 'react'
import {BookOpenText, Download, SendHorizontal} from 'lucide-react'
import {Evidence, Modal, Notice} from './shared'
import {request} from './client'
import ImageReview from './ImageReview.jsx'
import './seriesResults.css'

function download(blob,ext) {
  const link=document.createElement('a')
  link.download='复诊资料摘要-研究草稿.'+ext
  link.href=URL.createObjectURL(blob)
  link.click()
  setTimeout(()=>URL.revokeObjectURL(link.href),1000)
}

const signed=n=>(n>0?'+':'')+n

function Trend({track,index,inspect}) {
  const {points,total,deltas}=track
  const [active,select]=useState(points.length-1)
  const point=points[active]
  const peak=Math.max(...points.map(p=>p.mm))
  const xy=points.map(({mm},i)=>({x:100*i/(points.length-1),y:100*(1-mm/peak)}))
  const label='第 '+(index+1)+' 组 · '+points[0].site
  return <section className="visit-trend" aria-label={label}>
    <div className="series-actions"><strong>{label}　最大径（mm）</strong>
      <span>{points.length} 期 · 末次减首次 <b>{signed(total)} mm</b></span></div>
    <div className="visit-scroll">
      <div className="visit-plot" style={{minWidth:(points.length-1)*88}}>
        <span className="visit-max">{peak}</span><span className="visit-zero">0</span>
        <svg aria-hidden="true" viewBox="0 0 100 100" preserveAspectRatio="none">
          <polyline points={xy.map(p=>p.x+','+p.y).join(' ')} fill="none" stroke="currentColor"
            strokeWidth="2" vectorEffect="non-scaling-stroke"/>
        </svg>
        {points.map((p,i)=><button type="button" key={p.ref} className="visit-dot"
          style={{left:xy[i].x+'%',top:xy[i].y+'%'}} aria-pressed={i===active}
          aria-label={p.date+' '+p.mm+' mm '+p.ref} onFocus={()=>select(i)} onClick={()=>select(i)}
          onPointerEnter={e=>{if(e.pointerType==='mouse') select(i)}}>
          <span>{p.mm}</span>
        </button>)}
        {points.map((p,i)=><time key={p.ref} style={{left:xy[i].x+'%'}}>{p.date}</time>)}
      </div>
    </div>
    <div className="visit-focus">
      <span>{point.date}　{point.site}　<strong>{point.mm} mm</strong></span>
      <span>{active?'较上次 '+signed(deltas[active-1])+' mm':'首次记录'}</span>
      <button type="button" className="link" onClick={()=>inspect(point.ref)}>查看 {point.ref} 原文</button>
    </div>
  </section>
}

function Questions({data,payload,inspect}) {
  const [question,type]=useState('')
  const [answer,show]=useState(null)
  const [busy,wait]=useState(false)
  const [evidence,read]=useState('')
  const [error,warn]=useState('')
  const pending=useRef()
  useEffect(()=>()=>pending.current?.abort(),[])
  async function ask(text) {
    if (busy || !text.trim()) return
    const job=pending.current=new AbortController()
    type(text)
    show(null)
    warn('')
    wait(true)
    try {
      const result=await request('/reports/series/ask',{...payload,question:text.trim()},'POST',job.signal)
      if (!job.signal.aborted) show(result)
    } catch(e) {
      if (!job.signal.aborted) warn(e.message)
    } finally {wait(false)}
  }
  const prompts=[...(data.tracks.length?['最大径变化多少？']:['检查时间线']), '有哪些待核事项？',
    ...(payload.links?.length?['查看原图复测']:[]),
    ...(data.items.some(item=>item.role==='pathology')?['查看病理摘录']:[]),
    ...data.topics.slice(0,3).map(t=>t+'是什么意思？')]
  return <section className="visit-qa">
    <h3>问这份报告</h3>
    <p className="small">在本机核对读数、日期和待核项，或查阅报告术语的文献定义。问答不写入导出文件。</p>
    <div className="visit-prompts">{prompts.map(p=>
      <button key={p} disabled={busy} type="button" onClick={()=>ask(p)}>{p}</button>)}</div>
    <form onSubmit={e=>{e.preventDefault();ask(question)}}>
      <input aria-label="针对报告提问" maxLength={200} value={question} disabled={busy} placeholder="输入关于本次报告的问题"
        onChange={e=>{type(e.target.value);show(null);warn('')}}/>
      <button className="primary" disabled={busy || !question.trim()}><SendHorizontal/>{busy?'核对中':'提问'}</button>
    </form>
    <Notice text={error}/>
    {answer && <div className="visit-answer" role="status">
      <b>{{records:'报告记录',literature:'术语释义',unavailable:'暂无法回答'}[answer.kind]}</b>
      <p>{answer.answer}</p>
      {answer.citations.map(c=><div key={c.evidence_id}>
        <blockquote>{c.text}</blockquote>
        <button className="link" onClick={()=>read(c.evidence_id)}>
          <BookOpenText/>第 {c.page} 页 · 查看文献原文</button>
      </div>)}
      {!!answer.refs.length && <div className="visit-refs">报告出处
        {answer.refs.map(ref=><button className="link" key={ref} onClick={()=>inspect(ref)}>{ref}</button>)}
      </div>}
    </div>}
    {evidence && <Evidence id={evidence} close={()=>read('')}/>}
  </section>
}

export default function SeriesResults({data,review,output,pictures}) {
  const [records,setRecords]=useState([])
  const [include,attach]=useState(false)
  const [source,inspect]=useState('')
  const [busy,wait]=useState(false)
  const [error,warn]=useState('')
  const pending=useRef()
  useEffect(()=>()=>pending.current?.abort(),[])
  const payload={review,receipt:data.receipt,...(records.length && {links:records.map(r=>r.link)})}
  const summary=data.summary+(records.length?'\n\n原图与报告复核 · 人工关联，复测不计入趋势\n'+records.map(r=>r.note).join('\n\n'):'')
  const doc=source && review.documents[Number(source.slice(1).split('.')[0])-1]
  const row=source && data.items.flatMap(item=>item.rows).find(r=>r.key===source)
  const focus=row?.line || Number(source.split('.L')[1])
  async function pdf() {
    const job=pending.current=new AbortController()
    wait(true)
    warn('')
    try {
      const response=await fetch('/reports/series/pdf',{method:'POST',mode:'same-origin',redirect:'error',
        headers:{'Content-Type':'application/json','X-Med-Evidence':'local'},
        body:JSON.stringify({...payload,...(include && {previews:records.map(r=>r.preview.split(',')[1])})}),
        signal:AbortSignal.any([job.signal,AbortSignal.timeout(60000)])})
      if (!response.ok || !response.headers.get('content-type')?.startsWith('application/pdf')) {
        const detail=(await response.json().catch(()=>null))?.detail
        warn(typeof detail==='string'?detail:'请核对资料后重新生成摘要。')
        return
      }
      const blob=await response.blob()
      if (!job.signal.aborted) download(blob,'pdf')
    } catch {
      if (!job.signal.aborted) warn('未能下载 PDF，请检查本机服务。')
    } finally {wait(false)}
  }
  return <section className="card visit-results" ref={output}>
    <div className="series-actions">
      <h2>复诊资料摘要</h2>
      <div className="visit-download">
        <button className="quiet" onClick={()=>download(new Blob([summary],{type:'text/plain;charset=utf-8'}),'txt')}>下载 TXT</button>
        <button className="primary" onClick={pdf} disabled={busy}><Download/>{busy?'正在排版':'下载 PDF'}</button>
      </div>
    </div>
    <Notice text={error}/>
    {!!records.length && <label><input type="checkbox" disabled={busy} checked={include} onChange={e=>attach(e.target.checked)}/>
      PDF 附上已核对的 {records.length} 张缩略图（请确认图中没有个人信息）</label>}
    {data.tracks.length>0 && <p className="small">按检查顺序等距绘制。选择数据点核对原文，数字差异不代表病情变化。</p>}
    {data.tracks.map((track,index)=><Trend key={index} {...{track,index,inspect}}/>)}
    <ImageReview {...{data,payload,inspect,pictures,records,busy}} change={rows=>{setRecords(rows);attach(false)}}/>
    <Questions key={records.map(r=>r.link.fingerprint).join()} {...{data,payload,inspect}}/>
    <details className="visit-full"><summary>查看完整摘要与来源</summary><pre>{summary}</pre></details>
    {doc && <Modal title={source+' · 报告原文'} close={()=>inspect('')}>
      {records.filter(r=>r.link.source===source || r.link.source.split('.')[0]===source).map(({link,preview,note})=>
        <figure className="review-linked" key={link.fingerprint}><img src={preview} alt="关联原图预览" />
          <figcaption>{note}</figcaption></figure>)}
      <ol className="visit-original">{doc.text.split(/\r\n?|\n/).map((line,i)=>
        <li key={i} ref={focus===i+1?el=>{if(el) requestAnimationFrame(()=>el.scrollIntoView({block:'center'}))}:null}>
          {focus===i+1?<mark>{line}</mark>:line}
        </li>)}</ol>
    </Modal>}
  </section>
}
