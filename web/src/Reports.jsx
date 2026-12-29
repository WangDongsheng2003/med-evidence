import { useRef, useState } from 'react'
import { ArrowRight, Download, FileText, Files, ListChecks, ScanText, Sparkles, Upload } from 'lucide-react'
import { request } from './client'
import { Notice, Busy } from './shared'
import { eligible, reportCSV, sample, toolNames } from './report'
import './reports.css'
import {ScanImport} from './ScanImport.jsx'
import ReportSeries from './ReportSeries.jsx'

function Editor({ title, text, change, load, disabled, optional }) {
  const input = useRef(null)
  return <section className="card reportEdit">
    <div className="row">
      <h2><FileText />{title}{optional && <small>对比时填写</small>}</h2>
      <button disabled={disabled} className="quiet" onClick={() => input.current.click()}><Upload />导入</button>
      <input type="file" aria-label={'导入' + title} ref={input} hidden accept=".pdf,.txt"
        onChange={e => { const file = e.target.files[0]; e.target.value = ''; if (file) load(file) }}/>
    </div>
    <textarea value={text} aria-label={title} disabled={disabled} maxLength={24000} spellCheck={false}
      onChange={e => change(e.target.value)} placeholder="粘贴脱敏的超声所见，每行一个结节。请将位置、尺寸和描述放在同一行。"/>
    <div className="row"><small>文字版 PDF / UTF-8 TXT · 最大 6 MiB</small><small>{text.length} 字</small></div>
    <ScanImport disabled={disabled} title={title} accept={change} label={(text?'替换':'填入')+title}/>
  </section>
}

function label(row) {
  return '#' + row.id + ' ' + ((row.site + row.level) || '位置待核') +
    (row.maximum_mm ? ' · ' + row.maximum_mm + ' mm' : ' · 尺寸待核')
}

function Records({ group, title, previous, pairs, select, comparisons, disabled }) {
  return <section className="card reportList">
    <div className="row"><h2><ListChecks />{title} · {group.rows.length} 条</h2><small>分级仅抄录原文</small></div>
    {group.alerts.map(a => <p className="reportWarning" key={a}>{a}</p>)}
    {group.rows.map(row => {
      const missing = group.checks?.find(c => c.id === row.id)?.missing
      const options = previous?.rows.filter(p => eligible(row, p))
      const diff = comparisons?.find(c => c.current === row.id)
      return <article key={row.id}>
        <div className="reportFacts">
          <strong>#{row.id}　{row.site + row.level || '位置待核'}</strong>
          <b>{row.dimensions_mm.length ? row.dimensions_mm.join(' × ') + ' mm' : '尺寸待核'}</b>
          <span>{[row.composition,row.echo,row.margin,row.shape,row.recorded_grade].filter(Boolean).join(' · ') || '未提取到描述字段'}</span>
        </div>
        <p className="reportQuote">第 {row.line} 行　{row.quote}</p>
        {row.warnings.map(w => <p className="reportWarning" key={w}>{w}</p>)}
        {!!missing?.length && <p className="reportWarning">未提取到　{missing.join('、')}</p>}
        {previous && <div className="pairRow">
          {options.length ? <label>对应上次
            <select aria-label={'本次记录 ' + row.id + ' 对应上次'} disabled={disabled}
              value={pairs[row.id] || ''} onChange={e => select(row.id, Number(e.target.value))}>
              <option value="">请选择同一结节</option>
              {options.map(p => <option key={p.id} value={p.id}
                disabled={Object.values(pairs).includes(p.id) && pairs[row.id] !== p.id}>{label(p)}</option>)}
            </select>
          </label> : <span className="small">无同侧且尺寸明确的可选记录，请核对两份原文。</span>}
          {diff && <b>最大径　{previous.rows[diff.previous-1].maximum_mm} → {row.maximum_mm} mm
            <span className="reportDelta">{diff.delta_mm > 0 ? '+' : ''}{diff.delta_mm} mm</span></b>}
        </div>}
      </article>
    })}
  </section>
}

function download(data, csv) {
  const blob = new Blob([csv ? reportCSV(data) : JSON.stringify(data, null, 2)],
    { type: csv ? 'text/csv;charset=utf-8' : 'application/json' })
  const link = document.createElement('a')
  link.href = URL.createObjectURL(blob)
  link.download = '结节整理.' + (csv ? 'csv' : 'json')
  link.click()
  setTimeout(() => URL.revokeObjectURL(link.href), 1000)
}

export default function Reports({ localModel }) {
  const [series,setSeries]=useState(false)
  const [input, setInput] = useState({current:'', previous:''})
  const [task, setTask] = useState('')
  const [data, setData] = useState(null)
  const [pairs, setPairs] = useState({})
  const [error, setError] = useState('')
  const [busy, setBusy] = useState('')
  const output = useRef(null)
  const ready = !busy && input.current.trim()
  const selected = Object.entries(pairs).filter(([,j]) => j).map(([i,j]) => [Number(i),j])
  const dirty = selected.length > 0 && !data?.comparisons?.length
  function edit(next) {
    setInput(next)
    setData(null)
    setPairs({})
    setError('')
  }
  async function load(key, file) {
    setError('')
    if (file.size > 6*1024*1024) return setError('文件超过 6 MiB，请拆分后导入。')
    if (input[key] && !window.confirm('导入将替换这份报告，是否继续？')) return
    setBusy('正在本机读取文字')
    const form = new FormData()
    form.set('file', file)
    try {
      const result = await request('/reports/import', form)
      edit({...input, [key]:result.text})
    } catch (e) { setError(e.message) } finally { setBusy('') }
  }
  async function run(tool, confirm=false) {
    if (!ready) return
    setError('')
    setBusy(tool === 'auto' ? '本地模型正在选择工具' : '正在本机处理')
    if (!confirm) { setPairs({}); setData(null) }
    try {
      const payload = {...input, tool, instruction:tool === 'auto' ? task : '', pairs:confirm ? selected : []}
      const result = await request('/reports/run', payload)
      setData(confirm ? {...result, selected_by:data.selected_by, pairing:'manual'} : result)
      requestAnimationFrame(() => output.current?.scrollIntoView({block:'nearest'}))
    } catch (e) { setError(e.message) } finally { setBusy('') }
  }
  function choose(id, prior) {
    setPairs({...pairs,[id]:prior})
    setData({...data,comparisons:[],trace:data.trace.filter(step => step.tool !== 'compare_reports')})
  }
  if (series) return <ReportSeries close={()=>setSeries(false)}/>
  return <div className="reports">
    <div className="intro">
      <div><h1>超声报告工具</h1><p>核对两次超声，或进入复诊资料整理批量导入多期报告。</p></div>
      <div className="actions">
        <button className="primary" disabled={!!busy} onClick={()=>setSeries(true)}>复诊资料整理</button>
        <button className="secondary" disabled={!!busy} onClick={() => {
          if ((!input.current && !input.previous) || window.confirm('替换为两份合成示例？')) edit(sample)
        }}><Files />载入示例</button>
        <button className="quiet" disabled={!!busy} onClick={() => { edit({current:'',previous:''}); setTask('') }}>清空</button>
      </div>
    </div>
    <div className="reportEditors">{['current','previous'].map(key =>
      <Editor key={key} title={key === 'current' ? '本次报告' : '上次报告'} optional={key === 'previous'}
        text={input[key]} disabled={!!busy} change={v => edit({...input,[key]:v})} load={file => load(key,file)}/>)}</div>
    <div className="card toolPanel">
      <div className="actions">
        <button className="secondary" disabled={!ready} onClick={() => run('extract_nodules')}><ScanText />提取结节</button>
        <button className="secondary" disabled={!ready} onClick={() => run('check_report')}><ListChecks />核对缺项</button>
        <button className="primary" disabled={!ready || !input.previous.trim()} onClick={() => run('compare_reports')}><Files />复查对比</button>
      </div>
      {localModel && <form onSubmit={e => {e.preventDefault(); if (task.trim()) run('auto')}}>
        <Sparkles /><input aria-label="工具任务" value={task} disabled={!!busy} onChange={e => setTask(e.target.value)}
          placeholder="也可输入任务，如“对比两次结节尺寸”" maxLength={200}/>
        <button className="quiet" disabled={!ready || !task.trim()}>模型选工具<ArrowRight /></button>
      </form>}
    </div>
    <p className="small">仅使用已脱敏资料。报告在本机处理，不入库、不发往云端。导出含原文，请妥善保管。提取结果需人工核对。</p>
    <Notice text={error}/>{busy && <Busy text={busy}/>}
    {data && <div ref={output} className="reportOutput">
      <div className="row">
        <div><h2>{data.selected_by === 'model' ? '本地模型选择' : '手动执行'} · {toolNames[data.tool]}</h2>
          <p className="small">{data.trace.map(s => toolNames[s.tool] + (s.input ? (s.input === 'current' ? '（本次）' : '（上次）') : '（' + s.count + ' 组）')).join(' → ')}</p>
        </div>
        {!!(data.current.rows.length || data.previous?.rows.length) && <div className="actions">
          <button className="secondary" disabled={!!busy || dirty} onClick={() => download(data,true)}><Download/>导出 CSV</button>
          <button className="quiet" disabled={!!busy || dirty} onClick={() => download(data,false)}>JSON</button>
        </div>}
      </div>
      {data.previous && <div className="pairGuide">
        <div>请确认同一人、同一结节及可比的测量方向。<p className="small">只列出同侧可选项，不自动配对。差值为本次最大径减去上次最大径。</p></div>
        <button className="primary" disabled={!!busy || !dirty} onClick={() => run('compare_reports',true)}>
          {data.comparisons.length ? '已计算' : '确认并计算'}（{selected.length}）</button>
      </div>}
      <Records group={data.current} title="本次" previous={data.previous} pairs={pairs} select={choose}
        comparisons={data.comparisons} disabled={!!busy}/>
      {data.previous && <Records group={data.previous} title="上次"/>}
    </div>}
  </div>
}
