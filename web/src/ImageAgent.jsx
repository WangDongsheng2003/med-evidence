import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { Bot, Play } from 'lucide-react'
import { request } from './client'
import ImageDraft from './ImageDraft.jsx'
import { describeRegion, labels, stepsFor, suggestedQuery } from './imageTools'
import './imageAgent.css'

const quickTools = ['measure', 'features']

function Results({ run, geometry, narrow, draftRef }) {
  const { steps, scale, selected, search, failure } = run
  const [lookup, setLookup] = useState(null)
  useEffect(() => {
    if (!search) return
    const controller = new AbortController()
    request('/search', search, 'POST', controller.signal)
      .then(data => { if (!controller.signal.aborted) setLookup(data) })
      .catch(err => { if (!controller.signal.aborted) setLookup({error:err.message}) })
    return () => controller.abort()
  }, [search])

  const region = !failure && describeRegion(geometry, scale, steps, selected)
  const issue = failure || region?.error
  const pending = (search && !lookup) || (steps[0] !== 'search' && !region && !issue)
  const partial = issue || lookup?.error || (steps.includes('features') && region && !region.features)
  const draft = !pending && !issue && (region?.measure || region?.features)
    ? <ImageDraft geometry={geometry} run={run} region={region} hits={lookup?.hits} draftRef={draftRef} /> : null
  if (run.quick) return <section className="ia-summary" aria-label="影像任务结果" role="status">
    {issue || (!region ? '正在测量…' : <>
      <strong>{region.region}</strong>
      <span>{region.measure}</span>
      <span>{region.features || '未获得特征'}</span>
      {draft}
    </>)}
  </section>
  return <section className="ia-result" aria-label="影像任务结果">
    <strong role="status">{pending ? '正在处理' : partial ? '部分步骤未完成' : '执行摘要'}</strong>
    <ol>{steps.map(id => {
      let value
      if (id === 'search') {
        value = !lookup ? '检索中…' : lookup.error || (lookup.hits.length ?
          '找到 ' + lookup.hits.length + ' 条相关片段' : '没有命中，请修改关键词')
      } else if (id === 'segment' || id === 'reuse') {
        value = issue || region?.region || '正在计算区域…'
      } else {
        value = issue ? '已跳过' : !region ? '等待区域计算…' : region[id] || '未获得结果'
      }
      return <li key={id}><b>{labels[id]}</b>　{value}</li>
    })}</ol>
    {!!lookup?.hits?.length && <button className="link" onClick={() =>
      narrow({collection:search.collection, source:''}, {question:search.question, k:search.k, result:lookup})}>
      在知识检索中查看
    </button>}
    {steps.includes('measure') && !scale && !issue && <p>未标定，仅显示像素。可在「手动量距」里标定后重跑。</p>}
    {steps[0] !== 'search' && <p>候选轮廓和亮点需人工复核。</p>}
    {draft}
  </section>
}

export default function ImageAgent({ editor:e, geometry, scale, catalog, narrow, draftRef, savedDraft }) {
  const [custom, setCustom] = useState(false)
  const [text, setText] = useState('')
  const [plan, setPlan] = useState(null)
  const [query, setQuery] = useState('')
  // Restore an existing draft without replaying a search or sending any model request.
  const [run, setRun] = useState(() => savedDraft ?
    {...savedDraft.run, id:0, quick:true, savedDraft} : null)
  const [busy, setBusy] = useState('')
  const [notice, setNotice] = useState('')
  const pending = useRef(null)
  const observed = useRef(null)
  const serial = useRef(0)
  const steps = stepsFor(custom ? plan?.tools : quickTools, !!e.result)
  const needsMask = steps.includes('segment')
  const lookup = steps.includes('search')
  const blocked = !needsMask ? '' : custom && plan.requires_mask ? '任务禁止自动分割，请先导入掩膜。' :
    e.tool === 'box' ? '请先在原图拖出选框，或取消框选。' :
    e.busy === 'check' ? '正在检查本机模型…' :
    !e.status?.ready ? '请检查本机分割模型，或先导入掩膜。' : ''
  const collection = catalog?.documents.some(d => d.collection === '甲状腺超声') ? '甲状腺超声' : ''

  useEffect(() => () => pending.current?.abort(), [])
  // A report belongs to one exact selection. Never carry its numbers into another region.
  useLayoutEffect(() => {
    if (!run || observed.current !== run) {
      observed.current = run
      return
    }
    setRun(null)
    if (!run.quick) setNotice('任务输入有变化，请重新执行。')
  }, [run, e.pixels, e.anchor, e.region, scale, run?.search ? catalog : null])

  function clear() {
    setRun(null)
    setNotice('')
  }

  async function planTask() {
    clear()
    setBusy('正在规划…')
    setPlan(null)
    const controller = new AbortController()
    pending.current = controller
    try {
      const data = await request('/ultrasound/plan', {instruction:text.trim()}, 'POST', controller.signal)
      if (controller.signal.aborted) return
      if (!stepsFor(data.tools, false).length) throw new Error('没有可用工具，请手动选择。')
      setPlan(data)
      setQuery(suggestedQuery(text))
    } catch (err) {
      if (!controller.signal.aborted) setNotice(err.message + ' 可点「手动选择」。')
    } finally {
      if (!controller.signal.aborted) setBusy('')
    }
  }

  function manual(tools) {
    clear()
    if (!plan) setQuery(suggestedQuery(text))
    setPlan({tools, selected_by:'manual', requires_mask:plan?.requires_mask})
  }

  async function execute() {
    clear()
    const snapshot = {steps, scale, quick:!custom, selected:!!e.anchor, id:++serial.current,
      mask:e.result?.binary ? '导入掩膜' : '模型分割', edits:e.strokes.length,
      search:lookup ? {question:query.trim(), k:3, collection} : null}
    if (needsMask) {
      setBusy('正在分割…')
      const prediction = await e.run('model')
      if (!prediction) snapshot.failure = '分割失败，请查看下方分割面板。'
      setBusy('')
    }
    setRun(snapshot)
  }

  return <section className={'card ia' + (custom ? '' : ' ia-quick')} aria-label="超声分析工具">
    <div className="ia-form">
      <div className="ia-title">
        <h2><Bot />超声分析工具</h2>
        {!custom && <span>{blocked || (busy ? '正在分割…' : e.result ? '复用当前掩膜，保留手工修正' :
          e.roi ? '分析框选区域' : '默认分析全图，也可先框选目标')}</span>}
        <button className="link" disabled={!!busy} aria-expanded={custom}
          onClick={() => {clear(); setCustom(!custom)}}>{custom ? '收起自定义' : '自定义任务'}</button>
        {!custom && <button className="primary" disabled={!!busy || !!e.busy || !!blocked}
          onClick={execute}><Play />一键分析</button>}
      </div>
      {custom && <>
      <form onSubmit={event => {event.preventDefault(); if (!busy && text.trim()) planTask()}}>
        <textarea value={text} rows={2} maxLength={200} aria-label="影像任务" placeholder="例如，测量大小并提取灰度特征"
          disabled={!!busy} onChange={ev => {clear(); setText(ev.target.value); setPlan(null)}} />
        <button className="primary" disabled={!!busy || !text.trim()}>{busy || '生成计划'}</button>
      </form>
      <div className="ia-buttons">
        <button className="link" disabled={!!busy} onClick={() => manual(plan?.tools || quickTools)}>手动选择</button>
        {busy === '正在规划…' && <button className="link" onClick={() => {
          pending.current?.abort(); setBusy('')
        }}>取消规划</button>}
        {!plan && <span>规划只读取任务文字。请勿输入个人信息。</span>}
        {plan && <span>{({model:'本地模型规划',rule:'按明确指令规划',manual:'手动选择'})[plan.selected_by]} · 执行前可调整</span>}
      </div>
      {plan && <>
        <div className="ia-buttons">
          {['segment','measure','features','search'].map(id => {
            const required = id === 'segment' && plan.tools.some(t => t === 'measure' || t === 'features')
            const checked = required || plan.tools.includes(id)
            return <button key={id} className="secondary" aria-pressed={checked} disabled={!!busy || required}
              onClick={() => manual(checked ? plan.tools.filter(t => t !== id) : [...plan.tools, id])}>
              {id === 'segment' && e.result ? labels.reuse : labels[id]}</button>
          })}
        </div>
        {lookup && <label>检索词 · {collection || '全部本地文献'}
          <input aria-label="影像检索词" value={query} maxLength={200} disabled={!!busy}
            onChange={ev => {clear(); setQuery(ev.target.value)}} />
        </label>}
        <div className="ia-buttons">
          <button className="primary" onClick={execute}
            disabled={!!busy || !!e.busy || !steps.length || !!blocked || (lookup && !query.trim())}>
            <Play />{run ? '重新执行' : '执行计划'}
          </button>
          <span>{blocked || (steps.includes('reuse') ? '执行时复用当前掩膜。如需重分割，请点下方「自动分割」。' :
            needsMask ? (e.roi ? '对框选区域分割' : '对全图分割，可先在下方框选区域') :
            lookup ? '只检索文献，不处理图片。' : '请选择工具。')}</span>
        </div>
      </>}
      {notice && <p role="alert">{notice}</p>}
      </>}
    </div>
    {run && <Results key={run.id} run={run} geometry={geometry} narrow={narrow} draftRef={draftRef} />}
  </section>
}
