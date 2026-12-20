import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { Bot, Play } from 'lucide-react'
import { request } from './client'
import { describeRegion, labels, stepsFor, suggestedQuery } from './imageTools'
import './imageAgent.css'

const example = '帮我分割图片中的目标区域，测量大小，提取影像特征，并查找相关指南依据。'

function Results({ run, geometry, open }) {
  const { steps, scale, selected, search, failure } = run
  const [lookup, setLookup] = useState(null)
  useEffect(() => {
    if (!search) return
    const controller = new AbortController()
    request('/search', search, 'POST', controller.signal)
      .then(data => { if (!controller.signal.aborted) setLookup({hits:data.hits}) })
      .catch(err => { if (!controller.signal.aborted) setLookup({error:err.message}) })
    return () => controller.abort()
  }, [search])

  const region = !failure && describeRegion(geometry, scale, steps, selected)
  const issue = failure || region?.error
  const pending = (search && !lookup) || (steps[0] !== 'search' && !region && !issue)
  const partial = issue || lookup?.error || (steps.includes('features') && region && !region.features)
  return <section className="ia-result" aria-label="影像任务结果">
    <strong role="status">{pending ? '正在处理' : partial ? '部分步骤未完成' : '执行摘要'}</strong>
    <ol>{steps.map(id => {
      let value
      if (id === 'search') {
        value = !lookup ? '检索中…' : lookup.error || (lookup.hits.length ?
          '命中 ' + lookup.hits.length + ' 条候选片段，请打开原文核对' : '没有命中，请修改关键词')
      } else if (id === 'segment' || id === 'reuse') {
        value = issue || region?.region || '正在计算区域…'
      } else {
        value = issue ? '已跳过' : !region ? '等待区域计算…' : region[id] || '未获得结果'
      }
      return <li key={id}><b>{labels[id]}</b>　{value}</li>
    })}</ol>
    {lookup?.hits?.map((hit, i) => <button key={hit.evidence_id} className="link" title={hit.snippet}
      onClick={() => open(hit.evidence_id)}>[{i + 1}] 第 {hit.page} 页 · {hit.sources.join(' · ').replace(/\.pdf$/i, '')}</button>)}
    {steps.includes('measure') && !scale && !issue && <p>未标定，仅显示像素。可在「手动量距」里标定后重跑。</p>}
    <p>候选轮廓和亮点需人工复核。文献按关键词检索，不代表对本图的诊断。</p>
  </section>
}

export default function ImageAgent({ editor:e, geometry, scale, catalog, open }) {
  const [text, setText] = useState(example)
  const [plan, setPlan] = useState(null)
  const [query, setQuery] = useState('')
  const [run, setRun] = useState(null)
  const [busy, setBusy] = useState('')
  const [notice, setNotice] = useState('')
  const pending = useRef(null)
  const observed = useRef(null)
  const serial = useRef(0)
  const steps = stepsFor(plan?.tools, !!e.result)
  const needsMask = steps.includes('segment')
  const lookup = steps.includes('search')
  const blocked = !needsMask ? '' : plan.requires_mask ? '任务禁止自动分割，请先导入掩膜。' :
    e.tool === 'box' ? '请先在原图拖出选框，或取消框选。' :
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
    setNotice('图像选区、比例或文献有变化，请重新执行。')
  }, [run, e.pixels, e.anchor, e.region, scale, catalog])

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
    const snapshot = {steps, scale, selected:!!e.anchor, id:++serial.current,
      search:lookup ? {question:query.trim(), k:3, collection} : null}
    if (needsMask) {
      setBusy('正在分割…')
      const prediction = await e.run('model')
      if (!prediction) snapshot.failure = '分割失败，请查看下方分割面板。'
      setBusy('')
    }
    setRun(snapshot)
  }

  return <section className="card ia" aria-label="影像助手">
    <div className="ia-form">
      <div className="ia-title"><h2><Bot />影像助手</h2><span>本机处理 · 仅供研究</span></div>
      <form onSubmit={event => {event.preventDefault(); if (!busy && text.trim()) planTask()}}>
        <textarea value={text} rows={2} maxLength={200} aria-label="影像任务" placeholder="例如，测量大小并查找指南"
          disabled={!!busy} onChange={ev => {clear(); setText(ev.target.value); setPlan(null)}} />
        <button className="primary" disabled={!!busy || !text.trim()}>{busy || '生成计划'}</button>
      </form>
      <div className="ia-buttons">
        <button className="link" disabled={!!busy} onClick={() => manual(plan?.tools || ['measure','features'])}>手动选择</button>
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
    </div>
    {run && <Results key={run.id} run={run} geometry={geometry} open={open} />}
  </section>
}
