import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { ScanEye, SendHorizontal } from 'lucide-react'
import { Modal } from './shared'
import { request } from './client'
import { draftInputs } from './imageDraft.js'
import { drawPreview, packPreview, previewSize, recentTurns } from './vision'
import './vision.css'

export default function VisionChat({image, editor:e, geometry, scale, narrow}) {
  const canvas = useRef()
  const scroll = useRef()
  const pending = useRef()
  const [visible,setVisible] = useState(false)
  const [status,setStatus] = useState(null)
  const [turns,setTurns] = useState([])
  const [text,setText] = useState('')
  const [busy,setBusy] = useState(false)
  const [error,setError] = useState('')
  const [outline,setOutline] = useState(false)
  const [lookup,setLookup] = useState(false)
  const [w,h] = previewSize(e.region.w,e.region.h)
  const facts = draftInputs(geometry,{scale,selected:!!e.anchor,steps:['measure','features']})
  const waiting = !!e.pixels && !geometry
  const local = ['localhost','127.0.0.1','[::1]'].includes(location.hostname)

  function clear() {
    pending.current?.abort()
    setBusy(false)
    setError('')
    setTurns([])
    setText('')
  }
  useLayoutEffect(() => {
    clear()
    setOutline(false)
    setLookup(false)
    return () => pending.current?.abort()
  }, [e.region,e.pixels,e.anchor,scale])
  useLayoutEffect(() => {
    if (visible) drawPreview(canvas.current,image,e.region,outline ? e.pixels : null)
  }, [visible,image,e.region,e.pixels,outline])
  useEffect(() => {
    if (scroll.current) scroll.current.scrollTop = scroll.current.scrollHeight
  },[visible,turns,busy])

  async function check() {
    setStatus(null)
    if (!local) return setStatus({ready:false,message:'请使用本机地址打开工作台。'})
    const task = new AbortController()
    pending.current = task
    try {
      const result = await request('/vision',null,'GET',task.signal)
      if (!task.signal.aborted) setStatus(result)
    } catch (err) {
      if (!task.signal.aborted) setStatus({ready:false,message:err.message})
    }
  }
  function close() {
    pending.current?.abort()
    setBusy(false)
    setVisible(false)
  }
  async function ask(event) {
    event.preventDefault()
    const question = text.trim()
    if (!question || busy || !status?.ready || !local || waiting) return
    const task = new AbortController()
    pending.current = task
    setError('')
    setBusy(true)
    try {
      const body = {...packPreview(canvas.current),question,history:recentTurns(turns),
        cropped:!!e.roi,outline,lookup,facts}
      const result = await request('/vision/ask',body,'POST',task.signal)
      if (!task.signal.aborted) {
        setTurns(prev => [...prev.slice(-9),{question,...result}])
        setText('')
      }
    } catch (err) {
      if (!task.signal.aborted) setError(err.message)
    } finally {
      if (!task.signal.aborted) setBusy(false)
    }
  }

  return <>
    <button className="link" disabled={!!e.busy || e.tool==='box'} onClick={() => {setVisible(true);check()}}>
      <ScanEye />看图提问
    </button>
    {visible && <Modal title="看图提问" close={close}>
      <div className="vision">
        <canvas ref={canvas} aria-label="发送给本机模型的画面" />
        <div className="vision-row">
          <span>{e.roi ? '框选区域' : '全图'} · {w} × {h} · {waiting ? '正在计算' : facts ? '含工具读数' : '无工具读数'}</span>
          {e.pixels && <label><input type="checkbox" checked={outline} disabled={busy || !!turns.length}
            onChange={ev=>setOutline(ev.target.checked)} />叠加轮廓</label>}
        </div>
        {!status || !status.ready ? <div className="vision-off" role="status">
          {status ? status.message : '正在检查本机视觉服务…'}
          {status && local && <button className="link" onClick={check}>重新检查</button>}
        </div> : <>
          {!!turns.length && <div className="vision-turns" ref={scroll} role="log">
            {turns.map((turn,i) => <article key={i}>
              <strong>{turn.question}</strong><p>{turn.answer}</p>
              {!!turn.hits.length && <button className="link" onClick={() => {
                close()
                narrow({collection:turn.collection,source:''},{question:turn.question,k:2,
                  result:{hits:turn.hits,query_ms:turn.query_ms}})
              }}>查看背景资料</button>}
              {turn.lookup && !turn.hits.length && <small>本轮未检索到匹配资料。</small>}
            </article>)}
          </div>}
          <form onSubmit={ask}>
            <textarea aria-label="看图问题" value={text} onChange={ev => setText(ev.target.value)}
              placeholder="例如，描述中央区域与周围的灰度差异。" rows={2} maxLength={300} disabled={busy}/>
            <div className="vision-row">
              <label><input type="checkbox" checked={lookup} disabled={busy}
                onChange={ev=>setLookup(ev.target.checked)} />参考本地文献</label>
              {!!turns.length && <button type="button" className="link" disabled={busy} onClick={clear}>清空对话</button>}
              <button className="primary" disabled={!text.trim() || waiting || busy}>
                <SendHorizontal />{busy ? '正在看图…' : '发送'}
              </button>
            </div>
          </form>
          {error && <div className="vision-off" role="alert">{error}
            <button className="link" onClick={check}>重新检查</button></div>}
        </>}
        <small>请先脱敏，仅供研究。保留最近 3 轮上下文，更改选区或标定会清空对话。</small>
      </div>
    </Modal>}
  </>
}
