import { useEffect, useRef, useState } from 'react'
import { BookOpenText, X, ArrowUpRight, LoaderCircle, AlertCircle } from 'lucide-react'
import { request } from './client'
import { refusalReason } from './scoring'

export function Modal({ title, close, children }) {
  const ref = useRef()
  useEffect(() => {
    const d = ref.current
    d.showModal()
    return () => d.close()
  }, [])
  return (
    <dialog
      ref={ref}
      onCancel={(event) => { event.preventDefault(); close() }}
      onClick={(e) => {
        if (e.target === ref.current) close()
      }}
      aria-label={title}
    >
      <div className="modalBody">
        <div className="row">
          <h2>{title}</h2>
          <button onClick={close} aria-label="关闭">
            <X />
          </button>
        </div>
        {children}
      </div>
    </dialog>
  )
}

export function Notice({ text }) {
  return (
    text && (
      <div role="alert" className="notice">
        <AlertCircle />
        {text}
      </div>
    )
  )
}

export function Busy({ text = '正在处理' }) {
  return (
    <span className="busy" role="status">
      <LoaderCircle className="spin" />
      {text}…
    </span>
  )
}

export function Evidence({ id, close }) {
  const [quote, setQuote] = useState(null)
  const [error, setError] = useState('')
  useEffect(() => {
    let active = true
    request('/evidence/' + encodeURIComponent(id))
      .then((value) => {
        if (active) setQuote(value)
      })
      .catch((e) => {
        if (active) setError(e.message)
      })
    return () => {
      active = false
    }
  }, [id])
  return (
    <Modal title="原文核对" close={close}>
      {quote ? (
        <>
          <p className="source">
            <BookOpenText />
            {quote.sources.join(' · ')} · 第 {quote.page} 页
          </p>
          <blockquote>{quote.text}</blockquote>
          <p className="small">
            页内字符范围 [{quote.start}, {quote.end})
          </p>
          <code>{id}</code>
        </>
      ) : error ? (
        <Notice text={error} />
      ) : (
        <Busy text="正在回读" />
      )}
    </Modal>
  )
}

const steps = {
  measure: '测量',
  search: '检索',
  read: '回读',
  answer: '回答',
  model: '模型异常',
  rejected: '拦截',
  abstain: '拒答',
}

export function Usage({ stats }) {
  if (!stats) return null
  const { usage, ms, provider } = stats
  const cost = usage?.cny_range
  return <p className="small usage">
    {(ms / 1000).toFixed(2)} 秒
      {provider === 'offline' ? ' · 本机检索后停止，未调用回答模型' : usage
      ? ' · 输入 ' + usage.prompt_tokens + ' / 输出 ' + usage.completion_tokens + ' tokens'
      : ' · 未返回用量'}
    {cost && <span> · 估算 ¥{cost[0].toFixed(7)}–{cost[1].toFixed(7)}，以账单为准</span>}
  </p>
}

export function Supplementary({ items, open }) {
  if (!items?.length) return null
  return <details className="supplementary">
    <summary>补充来源（{items.length} 个片段）</summary>
    <p>这些页命中的问题词已由主引用覆盖，仍可能包含其他信息。</p>
    <div className="links">{items.map(item =>
      <button key={item.evidence_id} className="link" onClick={() => open(item.evidence_id)}>
        [{item.id}] {item.sources.join(' · ')} · 第 {item.page} 页 <ArrowUpRight />
      </button>)}</div>
  </details>
}

export function Subqueries({ parts }) {
  if (!parts?.length) return null
  return <details className="subqueries">
    <summary>原问题与 {parts.length} 个子问题分别检索</summary>
    <ol>{parts.map(part => <li key={part}>{part}</li>)}</ol>
  </details>
}

export function PartChecks({ data, parts }) {
  if (!data.part_checks?.length) return null
  const answered = data.status === 'answered' || data.outcome === 'answered' || data.outcome === 'false_answer'
  return <div className="partChecks">
    <strong>子问题核对</strong>
    <p className="small">按词项匹配候选，仍需核对原文是否回答了每一项。</p>
    {data.part_checks.map((check, i) => <div key={i}>
      <span>{parts[i]}</span>
      <b className={check.source == null ? 'warn' : ''}>
        {check.lookup && '补查 · '}{check.retry && '重新选证 · '}
        {check.source == null ? '缺少依据' : answered ? '[' + check.source + ']' : '候选已匹配'}
      </b>
    </div>)}
  </div>
}

export function Answer({ data, open }) {
  return (
    <>
      {data.trace?.length > 0 && (
        <div className="trace">
          {data.trace.map((step, i) => (
            <span key={i}>
              {steps[step.tool] || step.tool}
              {step.retry && ' · 重试'}
            </span>
          ))}
        </div>
      )}
      {data.part_checks?.length ? <PartChecks data={data} parts={data.subqueries} />
        : <Subqueries parts={data.subqueries} />}
      <div className="answer">{data.answer}</div>
      {data.status === 'abstained' && refusalReason(data.reason) &&
        <p className="small usage">{refusalReason(data.reason)}</p>}
      <Usage stats={data.stats} />
      <div className="links">
        {data.citations?.map((c) => (
          <button className="link" key={c.id} onClick={() => open(c.evidence_id)}>
            <BookOpenText />[{c.id}] {c.sources?.join(' · ') || '查看原文'}
            {c.page && ' · 第 ' + c.page + ' 页'}
            <ArrowUpRight />
          </button>
        ))}
      </div>
      <Supplementary items={data.supplementary} open={open} />
    </>
  )
}
