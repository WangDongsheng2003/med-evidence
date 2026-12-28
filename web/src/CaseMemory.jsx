import {useState} from 'react'
import {request} from './client'
import {listTasks, readVersion, saveCaseVersion} from './taskStore'
import {metadata, differences, relatedCases} from './caseMemory.js'
import {departments} from './mdt'
import {Modal} from './shared'

function recordText(data) {
  const report=JSON.parse(data.payload).report
  if (typeof report.report!=='string') throw new Error('无法读取记录')
  return report
}

function References({library,open}) {
  if (!library) return null
  return <details>
    <summary>本地文献 · {library.unavailable?'检索不可用':library.items.length+' 条候选'}</summary>
    <small>检索词「{library.query}」。仅供查阅，不作为本次病例所见。</small>
    {!library.items.length && <p>{library.invalid_scope?'原文献范围已失效，请重新选择后开始新病例。':
      library.unavailable?'请检查本地索引。':'未找到匹配片段，可在重新会诊时调整检索词。'}</p>}
    {library.items.map(item=><div key={item.id} className="memory-row">
      <b>[{item.id}] {item.title} · 第 {item.page} 页</b>
      {item.stale ? <small>原文已变更或暂不可用，请重新检索。</small> :
        <button className="link" onClick={()=>open(item.evidence_id)}>核对原文</button>}
      {!item.stale && <p>{item.snippet}</p>}
    </div>)}
  </details>
}

export function CaseMemory({data,open,disabled,children}) {
  const [confirming,confirm]=useState(false)
  const [busy,setBusy]=useState(false)
  const [error,warn]=useState('')
  const [saved,setSaved]=useState(null)
  const count=data.memory?.count || 0
  const changed=count>(saved?.count ?? (data.archiveSignature?data.memoryAtRestore:0))
  const [related,setRelated]=useState(null)
  const [reading,read]=useState(null)

  async function save() {
    setBusy(true)
    warn('')
    try {
      const record=await request('/assistant/mdt/archive',{snapshot:data.snapshot},'POST')
      const stored=recordText(record)
      if (stored.room!==data.room) throw new Error('会诊记录不一致，请重新载入。')
      const number=await saveCaseVersion(record,metadata(stored),saved?.signature || data.archiveSignature)
      setSaved({number,signature:record.signature,count:stored.memory?.count || 0})
      confirm(false)
    } catch(err) {
      warn(err.name==='Error'?err.message:'保存失败，请检查浏览器存储权限和剩余空间。')
    } finally {setBusy(false)}
  }
  async function lookup(item) {
    warn('')
    setBusy(true)
    try {
      if (!item) {
        read(null)
        setRelated(relatedCases(data,await listTasks()))
      } else {
        const other=recordText(await readVersion(item.id,item.record.number))
        if (other.room!==item.record.room) throw new Error()
        read({id:item.id,text:other.report})
      }
    } catch {warn('本地记录不可用或已删除，请重新查询。')}
    finally {setBusy(false)}
  }
  return <section className="case-memory">
    {data.restored && <small>已恢复病例文字，人工复核需重新确认。{data.needsFiles && '请重新添加影像或此前未读取的资料。'}</small>}
    <div className="memory-actions">
      <button className="link" disabled={disabled || busy} onClick={()=>{warn('');confirm(true)}}>保存病例</button>
      <button className="link" disabled={disabled || busy} onClick={()=>related?setRelated(null):lookup()}>
        {related?'收起相似记录':'查找相似记录'}</button>
      {children}
      {changed?<small role="status">有新追问，保存病例后可跨会话继续</small>:
        saved && <small role="status">已保存至任务历史 · V{saved.number}</small>}
    </div>
    {confirming && <Modal title="保存病例" close={()=>{if (!busy) {confirm(false);warn('')}}}>
      <div className="task-form">
        <strong>{data.case.number} · 第 {data.case.revision} 版</strong>
        <p>脱敏文字、工具读数、文献片段、版本对照和质控结果会明文保存在此浏览器，不含原文件或图片。共用设备请勿保存。</p>
        {count>0 && <p>一并保存最近 5 条追问摘要和依据编号。较早的追问仅保存主题、次数和对应编号。再次保存将更新本版记忆。</p>}
        <small>清除站点数据后记录会丢失。恢复会诊需要原工作台的本地校验文件。</small>
        {error && <p role="alert">{error}</p>}
        <button className="primary" onClick={save} disabled={busy}>{busy?'保存中…':'保存到本机'}</button>
      </div>
    </Modal>}
    {!confirming && error && <p role="alert">{error}</p>}
    {count>0 && <details className="case-recall">
      <summary>本版追问 · {count} 次</summary>
      {Object.values(data.memory.older).map(item=><small key={item.label}>较早 · {item.label} × {item.count}</small>)}
      {data.memory.recent.map((item,i)=><div key={i} className="memory-row">
        {item.question}<small>{item.label}　{item.refs.map(id=>'['+id+']').join(' ')}</small>
      </div>)}
      <small>追问摘要仅用于接续对话。核对内容请点击报告里的依据编号。</small>
    </details>}
    {data.contrast && <details>
      <summary>与第 {data.contrast.revision} 版对照</summary>
      {data.contrast.lines.map((row,i)=><p key={i}>{row.text} {row.refs.map(r=>'['+r+']').join(' ')}</p>)}
      {!data.contrast.lines.length && <p>未发现已提取的编号、侧别、尺寸、日期或导出状态有变化。</p>}
      <small>只对照同一病例的直接上一版。编号指向本版依据，完整对照请在任务历史选择两版存档。</small>
    </details>}
    {related && <div>
      <small>按病例原文中的共同标签查找，最多显示 3 份。记录只供对照，不参与本例分析或报告。</small>
      {!related.length && <p>没有找到至少两个标签相同的其他已保存病例。</p>}
      {related.map(item=><div className="memory-row" key={item.id}>
        <button className="link" disabled={busy} onClick={()=>reading?.id===item.id?read(null):lookup(item)}>
          {item.title} · 第 {item.record.revision} 版</button>
        <small>相同标签　{item.common.join('、')} · {item.record.note}</small>
        {reading?.id===item.id && <div className="memory-text">其他病例 · 本地只读记录{'\n'}{reading.text}</div>}
      </div>)}
    </div>}
    <References library={data.literature} open={open}/>
  </section>
}

export function CaseReading({version,follow}) {
  const {id,title,number,data,history}=version
  const [diff,setDiff]=useState(null)
  const [against,select]=useState('')
  const [error,warn]=useState('')
  const [busy,setBusy]=useState(false)
  let report
  try { report=recordText(data) }
  catch {return <p role="alert">无法读取此版本，请选择其他版本。</p>}
  async function compare(value) {
    select(value)
    setDiff(null)
    warn('')
    if (!value) return
    setBusy(true)
    try {
      const prior=recordText(await readVersion(id,Number(value)))
      setDiff(differences(prior,report,departments))
    } catch {warn('无法比较，记录已删除或无法读取。')}
    finally {setBusy(false)}
  }
  return <section className="task-reading">
    <h3>{title} · 存档 V{number}</h3>
    <p className="small">以下为本地文字预览。恢复时将校验记录，重新核对后才能导出。</p>
    <button className="primary" disabled={busy} onClick={()=>follow({caseArchive:data})}>恢复会诊</button>
    {history.length>1 && <div className="case-compare">
      <label>对比版本　<select aria-label="对比版本" disabled={busy} value={against} onChange={e=>compare(e.target.value)}>
        <option value="">选择存档</option>
        {history.filter(v=>v.number!==number).map(v=><option key={v.number} value={v.number}>V{v.number} · {v.note}</option>)}
      </select></label>
      {error && <p role="alert">{error}</p>}
      {diff && <div><b>V{against} → V{number} · {diff.length} 项字段变化</b>
        <small>仅比较提取字段、资料类型、读数和质控提示。请结合两版原文核实。</small>
        {diff.map(row=><div className="memory-row" key={row.label}><b>{row.label}</b>
          <p>V{against}　{row.previous || '未记录'}</p><p>V{number}　{row.current || '未记录'}</p>
        </div>)}</div>}
    </div>}
    <p className="memory-text">{report.report}</p>
  </section>
}
