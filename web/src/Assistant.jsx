import { useEffect, useRef, useState } from 'react'
import { Bot, Paperclip, SendHorizontal, X, RotateCcw, FileText, ScanLine } from 'lucide-react'
import { tools, planTask, executePlan } from './assistantPlan'
import { handlers, loadAttachment } from './assistantTools'
import { request } from './client'
import { drawPreview } from './vision'
import { Modal, Notice } from './shared'
import { imagePoint } from './calipers'
import { selection } from './maskEdit'
import { SaveTask } from './Tasks'
import './assistant.css'

const examples = {
  none:['检索甲状腺超声相关指南','像素间距缺失时如何记录面积？'],
  image:['描述图中明暗分布','观察图像边缘，说明看不清的地方'],
  thyroid:['分割并测量大小，查找相关指南','描述图中明暗分布'],
  document:['查找文中关于测量的原句','定位随访相关段落'],
  report:['帮我核对报告缺了哪些字段','提取结节尺寸并查找相关指南'],
}
const names = {image:'通用图片',thyroid:'甲状腺超声',document:'文字资料',report:'甲状腺超声报告'}

function Preview({attachment}) {
  const canvas = useRef()
  useEffect(() => {drawPreview(canvas.current,attachment.image,attachment.region)},[attachment])
  return <canvas ref={canvas} aria-label="图片预览" />
}

function Crop({attachment,close,apply}) {
  const {image,roi} = attachment
  const {width,height} = image
  const start = useRef()
  const [box,setBox] = useState(roi)
  const point = e => imagePoint(e.clientX,e.clientY,e.currentTarget.getBoundingClientRect(),width,height)
  function finish(e) {
    if (e.pointerId !== start.current?.id) return
    setBox(selection(start.current.p,point(e)))
    start.current = null
  }
  return <Modal title="框选目标" close={close}>
    <p className="small">在原图上拖动，框住目标并留出少量边缘。更改选区后需重新执行。</p>
    <div className="assistant-crop">
      <Preview attachment={{image,region:{x:0,y:0,w:width,h:height}}} />
      <svg viewBox={'0 0 ' + width + ' ' + height} preserveAspectRatio="none" aria-label="拖动框选目标"
        onPointerDown={e => {
          if (!e.isPrimary || e.button !== 0) return
          e.currentTarget.setPointerCapture(e.pointerId)
          start.current = {id:e.pointerId,p:point(e)}
        }}
        onPointerMove={e => {
          if (start.current?.id === e.pointerId) setBox(selection(start.current.p,point(e)))
        }} onPointerUp={finish} onPointerCancel={() => {start.current=null; setBox(roi)}}>
        {box && <rect x={box.x} y={box.y} width={box.w} height={box.h}
          fill="#23b5ab22" stroke="#ffe478" strokeWidth="2" vectorEffect="non-scaling-stroke" />}
      </svg>
    </div>
    <div className="assistant-actions">
      <button className="quiet" onClick={() => apply(null)}>恢复全图</button>
      <button className="primary" disabled={!box || box.w < 8 || box.h < 8}
        onClick={() => apply(box)}>使用选区</button>
    </div>
  </Modal>
}

function Step({step, open, inspect}) {
  const {id,state,value,error} = step
  return <section className="assistant-step">
    <div><b>{tools[id].label}</b><span data-state={state}>{state}</span></div>
    {error && <p className="assistant-error">{error}</p>}
    {value?.text && <details><summary>核对提取的全文 · {value.text.length} 字</summary>
      <p>{value.text}</p></details>}
    {value?.preview && <img alt="候选分割轮廓" src={value.preview} />}
    {value?.message && <p>{value.message}</p>}
    {value?.preview && <button className="link" onClick={inspect}>在超声原图中修正或标定 ↗</button>}
    {!!value?.hits?.length && <details>
      <summary>查看 {value.hits.length} 条候选片段</summary>
      {value.hits.map((hit,i) => <div key={hit.evidence_id}>
        <p>{hit.snippet}</p>
        <button className="link" onClick={() => open(hit.evidence_id)}>[{i+1}] 第 {hit.page} 页 · 查看原文</button>
      </div>)}
    </details>}
    {value?.citations?.map(c => <button className="link" key={c.id} onClick={() => open(c.evidence_id)}>
      [{c.id}] {c.sources?.join(' · ') || '查看原文'} {c.page && '· 第 ' + c.page + ' 页'}</button>)}
  </section>
}

function transcript(turns) {
  return turns.map(({question,steps}) => {
    const citations = []
    const answer = steps.map(({id,state,value,error}) => {
      for (const item of value?.hits || value?.citations || []) {
        citations.push({...item,id:citations.length+1})
      }
      return [tools[id].label + ' · ' + state,error || value?.message].filter(Boolean).join('\n')
    }).join('\n\n')
    return {question,answer,citations}
  })
}

export default function Assistant({open, managed, inspectImage}) {
  const [attachment,setAttachment] = useState(null)
  const [cropping,setCropping] = useState(false)
  const [kind,setKind] = useState('none')
  const [text,setText] = useState('')
  const [turns,setTurns] = useState([])
  const [busy,setBusy] = useState('')
  const [error,setError] = useState('')
  const [plan,setPlan] = useState(null)
  const [generation,setGeneration] = useState(0)
  const cache = useRef({})
  const pending = useRef()
  const input = useRef()
  const list = useRef()
  useEffect(() => () => attachment?.image?.close(),[attachment?.image])
  useEffect(() => () => pending.current?.abort(),[])
  useEffect(() => {
    if (list.current) list.current.scrollTop = list.current.scrollHeight
  },[turns])
  const question = text.trim()
  let steps = [], problem = ''
  try { steps = planTask(kind, question, cache.current, plan) }
  catch (err) { problem = err.message }

  function change(value) {
    setText(value)
    setPlan(null)
    setError('')
  }
  function reset(next, type) {
    cache.current = {}
    setAttachment(next)
    setKind(type)
    setGeneration(n => n+1)
    setTurns([])
    change('')
  }
  function canReset() {
    return !busy && (!turns.length || window.confirm('这将清空当前助手对话和临时结果，继续吗？'))
  }
  async function attach(file) {
    if (!file || !canReset()) return
    setBusy('读取附件')
    try {
      const next = await loadAttachment(file)
      reset(next,next.kind)
    } catch (err) {
      setError(err.name === 'InvalidStateError' ? '图片无法解码，请检查文件。' : err.message)
    } finally {setBusy('')}
  }
  async function suggest() {
    const controller = new AbortController()
    pending.current = controller
    setBusy('正在规划')
    setError('')
    try {
      const result = await request('/ultrasound/plan',{instruction:question},'POST',controller.signal)
      planTask(kind,question,cache.current,result)
      if (!controller.signal.aborted) setPlan(result)
    } catch (err) {
      if (!controller.signal.aborted) setError(err.message + ' 可继续使用默认计划。')
    } finally {setBusy('')}
  }
  async function execute(retry) {
    const last = turns.at(-1)
    const task = retry ? last.question : question
    const ids = retry ? last.steps.map(s => s.id) : steps
    if (busy || !ids.length) return
    const earlier = retry ? turns.slice(0,-1) : turns.slice(-19)
    const history = earlier.flatMap(t => {
      const answer = t.steps.find(s => s.id === 'vision')?.value?.message
      return answer ? [{question:t.question,answer}] : []
    })
    const controller = new AbortController()
    const signal = controller.signal
    pending.current = controller
    const available = {...cache.current}
    if (retry) for (const s of last.steps) if (s.value) available[s.id] = s.value
    const actions = handlers({kind,question:task,attachment,history,signal,managed})
    let progress = ids.map(id => ({id,state:'等待'}))
    const show = () => setTurns([...earlier,{question:task,steps:progress}])
    setBusy('正在执行')
    if (!retry) change('')
    setError('')
    show()
    try {
      await executePlan({kind,steps:ids,signal,previous:available,
        run:(id,values) => actions[id](values),
        update(id,state,value,error) {
          if (value && ['segment','measure','read'].includes(id)) cache.current[id] = value
          progress = progress.map(s => s.id === id ? {id,state,value,error} : s)
          show()
        }})
    } catch (err) {
      progress = progress.map(s => s.value || s.error ? s : {...s,state:'已停止',error:'未完成'})
      show()
      if (!signal.aborted) setError(err.message)
    } finally {setBusy('')}
  }
  const failed = turns.at(-1)?.steps.some(s => s.error)
  function inspect() {
    const {file,image} = attachment
    inspectImage({file:new Blob([file],{type:file.type}),width:image.width,height:image.height,
      segment:{result:cache.current.segment.result,padded:true,threshold:50,roi:attachment.roi}})
  }
  return <div className="assistant">
    {cropping && <Crop attachment={attachment} close={() => setCropping(false)} apply={roi => {
      if (!canReset()) return
      const {width,height} = attachment.image
      reset({...attachment,roi,region:roi || {x:0,y:0,w:width,h:height}},kind)
      setText(text)
      setCropping(false)
    }} />}
    <div className="intro">
      <div><h1>智能助手</h1><p>先核对工具计划，再在本机执行。请使用脱敏资料。</p></div>
      <div className="actions">
        {!!turns.length && <SaveTask key={generation} kind="assistant" disabled={!!busy}
          snapshot={() => ({summary:turns.length + ' 轮任务',data:{items:transcript(turns),scope:{},provider:'local'}})} />}
        <button className="secondary" disabled={!!busy} onClick={() => canReset() && reset(null,'none')}>
          <RotateCcw />新任务</button>
      </div>
    </div>
    <section className="card assistant-box">
      <div ref={list} className="assistant-list" role="log" aria-label="助手执行记录">
        {!turns.length && <div className="empty">
          <Bot /><h2>{attachment ? '想核对这份资料的哪些内容？' : '想从哪一步开始？'}</h2>
          <p>{attachment ? '选择下方示例，或直接输入任务。' : '直接提问查本地文献，或添加图片、文字版 PDF 和 TXT。'}</p>
          <div className="examples">{examples[kind].map(q =>
            <button className="secondary" key={q} disabled={!!busy} onClick={() => change(q)}>{q}</button>)}</div>
        </div>}
        {turns.map((turn,i) => <article key={i}>
          <div className="bubble">{turn.question}</div>
          {turn.steps.map(s => <Step key={s.id} step={s} open={open} inspect={inspect} />)}
        </article>)}
        {failed && !busy && <button className="link" onClick={() => execute(true)}>
          <RotateCcw />重试未完成步骤</button>}
      </div>
      <div className="assistant-controls">
        {attachment && <div className="assistant-file">
          {attachment.image ? <Preview attachment={attachment} /> : <FileText />}
          <div><b>{attachment.file.name}</b>
            <select aria-label="资料类型" value={kind} disabled={!!busy} onChange={e => {
              if (canReset()) reset(attachment,e.target.value)
            }}>
              {(attachment.image ? ['image','thyroid'] : ['document','report']).map(k =>
                <option key={k} value={k}>{names[k]}</option>)}
            </select>
          </div>
          {attachment.image && <button className="link" disabled={!!busy} onClick={() => setCropping(true)}>
            {attachment.roi ? '修改选区' : '框选目标'}</button>}
          <button className="quiet" aria-label="移除附件" disabled={!!busy}
            onClick={() => canReset() && reset(null,'none')}><X /></button>
        </div>}
        <Notice text={error} />
        <form onSubmit={e => {e.preventDefault();execute(false)}}>
          <textarea aria-label="助手任务" value={text} rows={2} disabled={!!busy} maxLength={300}
            placeholder={turns.length ? '继续输入任务或追问…' : '输入问题，或添加一份资料…'}
            onChange={e => change(e.target.value)} />
          <div className="assistant-actions">
            <input hidden type="file" ref={input} accept=".pdf,.txt,.png,.jpg,.jpeg" aria-label="选择助手附件"
              onChange={e => {attach(e.target.files[0]);e.target.value=''}} />
            <button type="button" className="quiet" disabled={!!busy} onClick={() => input.current.click()}>
              <Paperclip />{attachment ? '更换资料' : '添加资料'}</button>
            {kind === 'thyroid' && <button className="link" type="button" disabled={!!busy || !question || !!problem || question.length>200}
              onClick={() => plan ? setPlan(null) : suggest()}><ScanLine />{plan ? '恢复默认' : '本机模型规划'}</button>}
            {busy ? <button type="button" className="secondary" disabled={busy==='读取附件'}
              onClick={() => pending.current?.abort()}>{busy}{busy !== '读取附件' && ' · 停止'}</button> :
              <button className="primary" disabled={!steps.length}><SendHorizontal />执行</button>}
          </div>
        </form>
        <div className="assistant-plan" role="status">{problem || (steps.length ?
          (plan ? '本机建议' : '默认计划') + '　' + steps.map(id => tools[id].label + (cache.current[id] ? '（复用）' : '')).join(' → ')
          : attachment?.image ? (attachment.roi ? '已框选 · ' + attachment.roi.w + ' × ' + attachment.roi.h +
            ' px。当前使用框内画面。' : '通用图片仅看图。甲状腺超声可选择专用分割，建议先框选目标。') :
            '每次一份资料。短文档限 6 MiB、12 页、24,000 字，长文献请在文献管理中导入。')}</div>
      </div>
    </section>
  </div>
}
