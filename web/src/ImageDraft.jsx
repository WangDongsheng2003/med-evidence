import { useEffect, useImperativeHandle, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { Download, FileText, Printer } from 'lucide-react'
import { Modal } from './shared'
import { request } from './client'
import { draftInputs, localRecord, reportSections, reportText, verifyPassage } from './imageDraft.js'
import './draft.css'

function save(text) {
  const link = document.createElement('a')
  const url = URL.createObjectURL(new Blob(['\ufeff', text], {type:'text/plain;charset=utf-8'}))
  link.href = url
  link.download = '超声影像观察记录.txt'
  link.click()
  setTimeout(() => URL.revokeObjectURL(url), 1000)
}

function GrayDistribution({ gray }) {
  const peak = Math.max(...gray.histogram)
  if (!peak) return null
  return <figure>
    <figcaption>选区灰度分布 <span>均值 {gray.mean.toFixed(1)}　中位数 {gray.median}</span></figcaption>
    <svg viewBox="0 0 640 104" aria-label="从暗到亮的像素数量分布">
      {gray.histogram.map((count,i) => {
        const height = 94 * count / peak
        return <rect key={i} x={i*20 + 1} y={98-height} width="18" height={height} rx="2" fill="#15837c" />
      })}
      <path d="M0 99H640" stroke="#a6c7c6" />
    </svg>
    <div><span>0　暗</span><span>128</span><span>亮　255</span></div>
  </figure>
}

export default function ImageDraft({ geometry, run, region, hits, draftRef }) {
  const saved = run.savedDraft
  const [visible, setVisible] = useState(false)
  const [draft, setDraft] = useState(saved?.draft ?? null)
  const [description, setDescription] = useState(saved?.description ?? '')
  const [notes, setNotes] = useState(saved?.notes ?? '')
  const [confirmed, setConfirmed] = useState(false)
  const [sources, setSources] = useState(null)
  const [references, setReferences] = useState(saved?.references ?? [])
  const controller = useRef()
  const input = draftInputs(geometry, run)
  const record = localRecord(run, region, input)
  useImperativeHandle(draftRef, () => {
    if (!draft) return null
    const {steps, scale, selected, mask, edits} = run
    return {draft, description, notes, references, record, run:{steps, scale, selected, mask, edits}}
  })
  const canExport = confirmed && !!description.trim()
  const content = [record, draft, description, notes, references]
  useEffect(() => () => controller.current?.abort(), [])

  async function show() {
    setVisible(true)
    if (draft) return
    const task = new AbortController()
    controller.current = task
    let data
    try {
      const result = await request('/ultrasound/draft', input, 'POST', task.signal)
      data = {...result, origin:'本地模型'}
    } catch {
      data = {origin:'工具模板', description:record.facts,
        review:'请对照原图核对轮廓、选区和计量单位。'}
    }
    if (!task.signal.aborted) {
      setDraft(data)
      setDescription(data.description)
    }
  }

  async function loadSources() {
    if (sources) return
    setSources([])
    const {signal} = controller.current
    const passages = await Promise.all(hits.map(async hit => {
      try {
        const quote = await request('/evidence/' + encodeURIComponent(hit.evidence_id), null, 'GET', signal)
        return verifyPassage(hit, quote)
      } catch { return null }
    }))
    if (!signal.aborted) setSources(passages)
  }

  function close() {
    if (!draft) controller.current?.abort()
    setVisible(false)
  }

  return <>
    <button className="link draft-open" onClick={show}><FileText />{draft ? '查看草稿' : '生成草稿'}</button>
    {visible && <Modal title="超声观察草稿" close={close}>
      <div className="draft">
        <section className="draft-facts">
          <strong>{record.scope}</strong>
          <div>{record.facts}</div>
          {saved && saved.record.facts !== record.facts &&
            <div role="alert">重算结果有变化，请重新核对草稿。保存时的读数为 {saved.record.facts}</div>}
        </section>
        {!draft ? <div role="status">本地模型正在整理观察描述…</div> : <>
          <label>观察描述
            <textarea aria-label="观察描述" rows={4} maxLength={1600} value={description}
              onChange={e => {setDescription(e.target.value); setConfirmed(false)}} />
          </label>
          <div className="draft-hint">
            {draft.origin === '工具模板' ? '本地模型未生成有效内容，已按工具读数填入。' : '本地模型 · '}
            {draft.review}
          </div>
          <label>人工备注（选填）
            <textarea aria-label="人工备注" rows={2} maxLength={1200} placeholder="记录选区或人工复核情况，请勿填写个人信息"
              value={notes} onChange={e => {setNotes(e.target.value); setConfirmed(false)}} />
          </label>
          {!!hits?.length && <details onToggle={e => {if (e.currentTarget.open) loadSources()}}>
            <summary>附上背景参考（已选 {references.length}）</summary>
            <div className="draft-hint">仅附上勾选的原文。参考资料不能替代对这张图片的判断。</div>
            {!sources?.length && <div>正在核对本地原文…</div>}
            {sources?.map((source, i) => !source ?
              <div key={i}>片段 {i+1} 无法回读，请重新检索。</div> :
              <label className="draft-check" key={source.id}>
                <input type="checkbox" aria-label={'附上片段 ' + (i+1)} checked={references.includes(source)}
                  onChange={e => {
                    setReferences(e.target.checked ? [...references, source] : references.filter(r => r !== source))
                    setConfirmed(false)
                  }} />
                <span>{source.text}</span>
              </label>)}
          </details>}
          {saved && !!references.length && <details>
            <summary>已保存的背景参考（{references.length}）</summary>
            {references.map(ref => <p key={ref.id}>{ref.text}</p>)}
            <button className="link" onClick={() => {setReferences([]); setConfirmed(false)}}>移除背景参考</button>
          </details>}
          <div className="draft-hint">仅供研究。关闭草稿后可在图像预览旁保存任务。重新分析、换图或修改选区与标定会清空当前草稿。</div>
          <div className="draft-footer">
            <label className="draft-check"><input type="checkbox" checked={confirmed}
              onChange={e => setConfirmed(e.target.checked)} />我已核对读数和内容</label>
            <button className="link" disabled={!canExport}
              onClick={() => save(reportText(...content))}>
              <Download />导出 TXT
            </button>
            <button className="primary" disabled={!canExport} onClick={() => window.print()}>
              <Printer />打印 / 存为 PDF
            </button>
          </div>
        </>}
      </div>
    </Modal>}
    {visible && canExport && createPortal(<article className="draft-print" aria-hidden="true">
      <header><strong>MedEvidence</strong><span>研究草稿 · 不用于临床诊断</span></header>
      <h1>超声影像观察记录</h1>
      {reportSections(...content).map(([title, value], i) => <section key={title}>
        <h2>{title}</h2><p>{value}</p>
        {i === 1 && input.features && <GrayDistribution gray={geometry.features.gray} />}
      </section>)}
    </article>, document.body)}
  </>
}
