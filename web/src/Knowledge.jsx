import { useEffect, useState, useRef } from 'react'
import {
  Search,
  ArrowRight,
  FileText,
  LibraryBig,
} from 'lucide-react'
import { request } from './client'
import { Busy, Notice, Modal } from './shared'
import { ScopeFields } from './Documents'
import { SaveTask } from './Tasks'

const questions = ['像素间距缺失时保留什么？', '如何换算平方毫米面积？', '掩膜尺寸不一致时怎么办？']

function Examples({ select }) {
  return (
    <div className="examples">
      {questions.map((q) => (
        <button key={q} type="button" className="secondary" onClick={() => select(q)}>
          {q}
        </button>
      ))}
    </div>
  )
}

export function Library({ open, managed, catalog, scope, setScope, catalogError, imageSearch }) {
  const [question, setQuestion] = useState('')
  const [k, setK] = useState(3)
  const [busy, setBusy] = useState(false)
  const [result, setResult] = useState()
  const [error, setError] = useState('')
  const active = useRef(0)
  useEffect(() => {
    active.current++
    if (imageSearch) {
      setQuestion(imageSearch.question)
      setK(imageSearch.k)
    }
    setResult(imageSearch ? {...imageSearch.result, query:imageSearch.question} : null)
    setError('')
    setBusy(false)
  }, [scope, imageSearch])
  async function run(text) {
    if (!text.trim() || busy) return
    const id = ++active.current
    setQuestion(text)
    setBusy(true)
    setError('')
    setResult(null)
    try {
      const data = await request('/search', { question: text, k, ...(managed ? scope : {}) })
      if (id === active.current) setResult({...data, query:text})
    } catch (e) {
      if (id === active.current) setError(e.message)
    } finally {
      if (id === active.current) setBusy(false)
    }
  }
  return (
    <>
      <div className="intro">
        <div>
          <h1>知识检索</h1>
          <p>检索本地文献，核对命中片段的出处、页码与原文。</p>
        </div>
        {!!result?.hits.length && <SaveTask kind="library" snapshot={() => ({
          summary:result.hits.length + ' 条片段',
          data:{scope, source:catalog?.documents.find(d => d.id === scope.source)?.title,
            question:result.query, hits:result.hits},
        })} />}
      </div>
      <section className="card pad">
        {managed && <ScopeFields docs={catalog?.documents || []} scope={scope} onChange={setScope} />}
        <Notice text={catalogError} />
        <form
          className="searchBar"
          onSubmit={(e) => {
            e.preventDefault()
            run(question)
          }}
        >
          <input
            aria-label="检索问题"
            placeholder="输入关键词或问题"
            value={question}
            maxLength={400}
            onChange={(e) => setQuestion(e.target.value)}
          />
          <select aria-label="候选数量" value={k} onChange={(e) => setK(Number(e.target.value))}>
            {[1, 2, 3, 5, 10].map((i) => (
              <option key={i} value={i}>
                前 {i} 条
              </option>
            ))}
          </select>
          <button className="primary" disabled={!question.trim() || busy}>
            <Search />
            检索
          </button>
        </form>
        {!managed && <Examples select={run} />}
      </section>
      <Notice text={error} />
      <section className="card pad">
        <div className="row">
          <h2>
            <LibraryBig />
            检索结果
          </h2>
          {result && (
            <span className="small">
              {result.hits.length} 条片段 · {result.query_ms} ms
            </span>
          )}
        </div>
        {busy ? (
          <Busy text="正在检索" />
        ) : result?.hits.length ? (
          result.hits.map((hit, index) => (
            <article className="hit" key={hit.evidence_id}>
              <div className="row">
                <span className="source">
                  <FileText />
                  {index + 1}. {hit.sources.join(' · ')} · 第 {hit.page} 页
                </span>
                <button className="link" onClick={() => open(hit.evidence_id)}>
                  查看原文
                  <ArrowRight />
                </button>
              </div>
              <p>{hit.snippet}</p>
            </article>
          ))
        ) : (
          <div className="empty">
            <LibraryBig />
            {result ? '未找到相关片段，请尝试其他关键词。' : managed ? '选择检索范围，输入关键词或问题。' : '选择上方示例问题，或输入自己的检索词。'}
          </div>
        )}
      </section>
    </>
  )
}

export function Consent({ preview, close, confirm, saved, remember = true }) {
  const input = useRef()
  const [override,setOverride] = useState(false)
  const stored = preview.configured && !override
  return (
    <Modal title="确认发送至 DeepSeek" close={close}>
      <p>{preview.chat ? '以下对话' : '以下问题和原文片段'}将发送至 {preview.model}，可能产生费用。请勿发送个人信息或未获许可的资料。</p>
      <div className="qaPreview">
        {preview.data.history?.map((t,i)=><p key={i}>你　{t.question}<br/>助手　{t.answer}</p>)}
        <strong>{preview.data.question}</strong>
        {preview.data.evidence?.map(({ id, text }) => <p key={id}>[{id}] {text}</p>)}
      </div>
      <form className="qaKey" onSubmit={(e) => {
        e.preventDefault()
          confirm(stored ? '' : input.current.value.trim())
      }}>
        {stored ? <p>已配置本机加密密钥　<button type="button" className="link" onClick={()=>setOverride(true)}>临时换用其他密钥</button></p> : <label>DeepSeek API 密钥
          <input ref={input} type="password" required autoComplete="off" spellCheck={false}
            defaultValue={saved} pattern="[a-zA-Z0-9_\-]{16,160}" placeholder="只在本页临时使用" />
        </label>}
        {!stored && <p className="small">{remember ? '临时密钥仅在本页使用。' : '本次只评测这一题，密钥用后即清除。参考页和评测标注留在本机。'}</p>}
        <div className="row">
          <button type="button" className="quiet" onClick={close}>取消</button>
          <button className="primary">确认并发送</button>
        </div>
      </form>
    </Modal>
  )
}
