import {useEffect, useRef, useState} from 'react'
import {ArrowLeft, Files, Plus} from 'lucide-react'
import SeriesResults from './SeriesResults.jsx'
import {Busy, Notice} from './shared'
import {ScanImport} from './ScanImport'
import {readTool, request} from './client'
import {departments, specialties} from './mdt'
import {documentOf, exampleSeries, selectionOf, tracksOf} from './reportSeries'
import './series.css'

function ReviewRows({data,docs,selection,choose,compare,disabled}) {
  const rows=data.items.flatMap(item=>item.rows).filter(r=>!r.warnings.length)
  const selectable=compare && !data.blocked && new Set(rows.map(r=>r.date)).size>1
  const count=Math.min(60,Math.floor(rows.length/2))
  return <>
    <h2>按时间核对原文</h2>
    {selectable && <p className="small">同一个结节选同一组。预选仅依据目标号或同侧同部位，需对照原件。无法确认时选「不对比」。</p>}
    {compare && !data.blocked && !selectable && <p className="small">未找到两个不同检查日期的可比甲状腺读数，仅整理原文。</p>}
    {data.items.map(item=>{
      const doc=docs[Number(item.ref.slice(1))-1]
      return <article key={item.ref} className="series-record">
        <div className="series-heading"><b>{item.date || '日期待核'} {item.kind}</b> {departments[item.role]}
          <span>{item.ref} · {doc.name}{item.ocr?' · OCR':''}</span></div>
        {item.notes.filter(note=>!item.rows.some(r=>r.quote.includes(note.value))).map((note,i)=>
          <p key={i}>{note.value} <small>〔{note.ref}〕</small></p>)}
        {item.rows.map(row=><div key={row.key} className="series-target">
          <div>
            <strong>{row.site}{row.level} {row.target} {row.dimensions_mm.length>0 && row.dimensions_mm.join(' × ')+' mm'}</strong>
            <p>{row.quote} <small>〔{row.key} · 第 {row.line} 行〕</small></p>
            {!!row.warnings.length && <p className="series-warn">{row.warnings.join('，')}，暂不对比</p>}
          </div>
          {selectable && !row.warnings.length &&
            <select disabled={disabled} aria-label={row.key+' 对应目标'} value={selection[row.key] || ''}
              onChange={e=>choose(row.key,e.target.value)}>
              <option value="">不对比</option>
              {Array.from({length:count},(_,i)=><option key={i} value={i+1}>第 {i+1} 组</option>)}
            </select>}
        </div>)}
        {item.warnings.map((w,i)=><p key={i} className="series-warn">{w}</p>)}
        <details><summary>查看 {item.ref} 原文</summary>
          <ol>{doc.text.split(/\r\n?|\n/).map((s,i)=><li key={i}>{s}</li>)}</ol>
        </details>
      </article>
    })}
  </>
}

export default function ReportSeries({initial=[],close,compareInitially=true}) {
  const [docs,setDocs]=useState(()=>initial.filter(e=>e.text).map(({text,file,role})=>documentOf(text,file.name,role)))
  const pictures=initial.filter(e=>!e.text).map(e=>e.file)
  const [compare,setCompare]=useState(compareInitially)
  const [data,show]=useState(null)
  const [selection,select]=useState({})
  const [verified,verify]=useState(false)
  const [error,warn]=useState('')
  const [busy,wait]=useState('')
  const [open,setOpen]=useState(-1)
  const pending=useRef()
  const input=useRef()
  const output=useRef()
  useEffect(()=>()=>pending.current?.abort(),[])
  const groups=tracksOf(selection)
  const valid=docs.length && docs.every(d=>d.role && d.text.trim())
  function edit(next,index=-1) {
    setDocs(next)
    setOpen(index)
    show(null)
    select({})
    verify(false)
    warn('')
  }
  function add(text,ocr=false) {
    if (docs.length>=12) return warn('最多添加 12 份报告。')
    edit([...docs,documentOf(text,ocr?'扫描件转录':'粘贴的文字','',ocr)],docs.length)
  }
  async function load(files) {
    if (!files.length || busy) return
    if (files.length+docs.length>12) return warn('最多添加 12 份报告。')
    const controller=pending.current=new AbortController()
    const next=[...docs]
    const errors=[]
    for (const file of files) {
      wait('本机读取 '+file.name)
      try {
        if (!/\.(pdf|txt)$/i.test(file.name) || file.size>6*1024**2) throw new Error('请选择 6 MiB 以内的文字版 PDF 或 TXT。')
        const form=new FormData()
        form.append('file',file)
        const {text}=await readTool('/reports/import',form,controller.signal)
        next.push(documentOf(text,file.name))
      } catch (e) {
        if (controller.signal.aborted) return
        errors.push(file.name+' · '+e.message)
      }
    }
    if (controller.signal.aborted) return
    edit(next)
    warn(errors.join('　'))
    wait('')
  }
  function choose(key,value) {
    select({...selection,[key]:value})
    verify(false)
    show({...data,summary:'',tracks:[],trace:data.trace.filter(t=>!['生成摘要','计算已确认差值'].includes(t))})
    warn('')
  }
  async function run(confirmed) {
    if (!valid || busy) return
    const controller=pending.current=new AbortController()
    wait(confirmed?'生成摘要':'整理原文')
    warn('')
    try {
      const review={
        documents:docs.map(({role,text,ocr})=>({role,text,ocr})), compare,
        ...(confirmed && {confirmed:true,revision:data.revision,groups})
      }
      const result=await request('/reports/series',review,'POST',controller.signal)
      controller.signal.throwIfAborted()
      if (!confirmed) select(selectionOf(result.suggestions))
      show({...result,review})
      setOpen(-1)
      requestAnimationFrame(()=>output.current?.scrollIntoView({block:'start'}))
    } catch (e) {
      if (!controller.signal.aborted) warn([404,405].includes(e.status)?
        '当前工作台服务未加载复诊功能，请先保存其他任务，重启本机工作台再试。':e.message)
    } finally {wait('')}
  }
  return <div className="series">
    <div className="intro">
      <div><h1>复诊资料整理</h1><p>同一人的脱敏资料，最多 12 份。仅在本机处理，退出后清空本页。</p></div>
      <button className="secondary" disabled={!!busy} onClick={()=>{
        if (!docs.length || window.confirm('退出会清空本页的修改与摘要，确认返回？')) close()
      }}><ArrowLeft/>返回</button>
    </div>
    <section className="card">
      <div className="series-actions">
        <input hidden ref={input} type="file" multiple aria-label="批量导入报告" accept=".pdf,.txt"
          onChange={e=>{load([...e.target.files]);e.target.value=''}}/>
        <button className="secondary" disabled={!!busy || docs.length>=12} onClick={()=>input.current.click()}><Files/>添加报告</button>
        <button className="quiet" disabled={!!busy || docs.length>=12} onClick={()=>add('')}><Plus/>粘贴文字</button>
        {!docs.length && <button className="link" onClick={()=>edit(exampleSeries.map((text,i)=>documentOf(text,'模拟资料 '+(i+1))))}
          disabled={!!busy}>试用五份模拟资料</button>}
      </div>
      <p className="small">文字版 PDF 或 UTF-8 TXT，每份最多 6 MiB、12 页、24,000 字。每份对应一次检查。请核对科室、日期、单位和换行。</p>
      {!!pictures.length && <p className="series-match">已带入 {pictures.length} 张待核原图。生成病例摘要后，请逐张选择对应检查。</p>}
      {data?.summary && <p className="small">编辑资料、更改科室或分组会清空本轮原图关联及问答。</p>}
      {docs.map((doc,i)=>{
        const update=change=>edit(docs.map((d,n)=>i===n?{...d,...change}:d),open)
        return <div className="series-doc" key={i}>
          <div className="series-actions">
            <button className="link" aria-expanded={open===i} onClick={()=>setOpen(open===i?-1:i)}>R{i+1} · {doc.name}　{open===i?'收起':'编辑'}</button>
            <select value={doc.role} disabled={!!busy} aria-label={'R'+(i+1)+' 科室'} onChange={e=>update({role:e.target.value})}>
              <option value="">请选择科室</option>
              {specialties.map(k=><option key={k} value={k}>{departments[k]}</option>)}
            </select>
            <button className="quiet" disabled={!!busy} onClick={()=>edit(docs.filter((_,n)=>i!==n))}>移除</button>
          </div>
          {open===i && <textarea rows={5} maxLength={24000} aria-label={'R'+(i+1)+' 原文'} value={doc.text}
            disabled={!!busy} placeholder="粘贴脱敏原文。检查日期和结节描述请分行，每个结节单独一行。"
            onChange={e=>update({text:e.target.value,role:doc.role || documentOf(e.target.value,'').role})}/>}
        </div>
      })}
      <ScanImport title="复诊资料" disabled={!!busy || docs.length>=12} label="加入复诊资料" accept={text=>add(text,true)}/>
      {!!docs.length && <div className="series-actions">
        <label><input type="checkbox" checked={compare} disabled={!!busy}
          onChange={e=>{setCompare(e.target.checked);edit(docs)}}/> 对比多期甲状腺超声尺寸</label>
        {!data && <button className="primary" disabled={!!busy || !valid} onClick={()=>run(false)}>整理并核对</button>}
      </div>}
      {!valid && !!docs.length && <p className="series-warn">请补齐文字并为每份资料选择科室。</p>}
    </section>
    {data && <section className="card" ref={!data.summary?output:null}>
      <p className="small">{data.trace.join(' → ')}</p>
      {data.blocked && <h2 className="series-warn">暂停合并，请核对或移除冲突资料</h2>}
      {data.checks.map((c,i)=><p className={c.status==='match'?'series-match':'series-check'} key={i}><b>{c.title}</b>　{c.message} 〔{c.refs.join('、')}〕</p>)}
      <ReviewRows {...{data,docs,selection,choose,compare}} disabled={!!busy}/>
      {!data.blocked && !data.summary && <>
        {groups.some(g=>g.length<2) && <p className="series-warn">每组至少选择两期。单条记录请选择「不对比」。</p>}
        <label><input type="checkbox" checked={verified} disabled={!!busy} onChange={e=>verify(e.target.checked)}/>
          已核对资料属于同一人，确认日期、原文和科室{groups.length>0?'，每组为同一目标且测量方向可比':'，仅整理原文，不计算差值'}</label>
        <button className="primary" disabled={!!busy || !verified || groups.some(g=>g.length<2)}
          onClick={()=>run(true)}>生成病例摘要</button>
      </>}
    </section>}
    {busy && <Busy text={busy}/>}
    <Notice text={error}/>
    {data?.summary && <SeriesResults data={data} review={data.review} output={output} pictures={pictures}/>}
  </div>
}
