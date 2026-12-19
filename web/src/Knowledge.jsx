import { useEffect, useState, useRef } from 'react'
import {
  Search,
  ArrowRight,
  FileText,
  Plus,
  SendHorizontal,
  Bot,
  History,
  LibraryBig,
} from 'lucide-react'
import { request, historyTurn } from './client'
import { Answer, Busy, Notice } from './shared'
import { ScopeFields } from './Documents'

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

export function Library({ open, managed, catalog, scope, setScope, catalogError }) {
  const [question, setQuestion] = useState('')
  const [k, setK] = useState(3)
  const [busy, setBusy] = useState(false)
  const [result, setResult] = useState()
  const [error, setError] = useState('')
  const active = useRef(0)
  useEffect(() => {
    active.current++
    setResult(null)
    setError('')
    setBusy(false)
  }, [scope])
  async function run(text) {
    if (!text.trim() || busy) return
    const id = ++active.current
    setQuestion(text)
    setBusy(true)
    setError('')
    setResult(null)
    try {
      const data = await request('/search', { question: text, k, ...(managed ? scope : {}) })
      if (id === active.current) setResult(data)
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
            {[1, 3, 5, 10].map((i) => (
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

export function Chat({ open, managed }) {
  const [mode, setMode] = useState('agent')
  const [session, setSession] = useState('workbench')
  const [name, setName] = useState(session)
  const [turns, setTurns] = useState([])
  const [known, setKnown] = useState(() => {
    try {
      return sessionStorage.getItem('med-sessions')?.split(',') || ['workbench']
    } catch {
      return ['workbench']
    }
  })
  const [single, setSingle] = useState([])
  const [prompt, setPrompt] = useState('')
  const [loading, setLoading] = useState('')
  const [error, setError] = useState('')
  const box = useRef()
  const multi = mode === 'agent'
  const items = multi ? turns : single
  const [pending, setPending] = useState('')

  useEffect(() => {
    load(known[0])
  }, [])
  function remember(id) {
    const names = [id, ...known.filter((item) => item !== id)].slice(0, 20)
    setKnown(names)
    try {
      sessionStorage.setItem('med-sessions', names.join(','))
    } catch {
      /* Storage is optional. Keep the list in memory. */
    }
  }
  useEffect(() => {
    if (box.current) box.current.scrollTop = box.current.scrollHeight
  }, [items, loading])

  async function load(id) {
    if (!id.trim() || loading) return
    setLoading('正在回读会话')
    setError('')
    try {
      const data = await request('/sessions/' + encodeURIComponent(id.trim()) + '/history?answers=true')
      setSession(id.trim())
      setName(id.trim())
      setTurns(data.turns.map(historyTurn))
      remember(id.trim())
    } catch (e) {
      setError(e.message)
    } finally {
      setLoading('')
    }
  }
  function newChat() {
    const id = 'chat-' + Date.now().toString(36)
    remember(id)
    setSession(id)
    setName(id)
    setTurns([])
    setPrompt('')
    setError('')
  }
  async function send() {
    const question = prompt.trim()
    if (!question || loading) return
    setLoading('正在检索和核对原文')
    setPending(question)
    setError('')
    setPrompt('')
    try {
      const data = await request('/' + mode, multi ? { question, session, plan: true } : { question })
      const append = multi ? setTurns : setSingle
      append((list) => [...list, { ...data, question }].slice(-20))
    } catch (e) {
      setError(e.message)
      setPrompt(question)
    } finally {
      setLoading('')
      setPending('')
    }
  }
  return (
    <>
      <div className="intro">
        <div>
          <h1>智能问答</h1>
          <p>{managed ? '基于全部本地文献提问。请核对每条引用是否支持回答。' : '基于本地手册提问，查看回答引用和工具调用过程。'}</p>
        </div>
        <div className="segmented">
          {[
            ['agent', '多轮 Agent'],
            ['ask', '单次问答'],
          ].map(([key, label]) => (
            <button
              key={key}
              aria-pressed={key === mode}
              disabled={!!loading}
              onClick={() => {
                setMode(key)
                setError('')
              }}
            >
              {label}
            </button>
          ))}
        </div>
      </div>
      <section className="card chat">
        {multi && (
          <div className="chatbar">
            <form
              onSubmit={(e) => {
                e.preventDefault()
                load(name)
              }}
            >
              <input
                value={name}
                aria-label="会话名"
                list="names"
                maxLength={64}
                onChange={(e) => setName(e.target.value)}
              />
              <datalist id="names">
                {known.map((value) => (
                  <option key={value} value={value} />
                ))}
              </datalist>
              <button className="quiet" disabled={!!loading || !name.trim()}>
                <History />
                载入会话
              </button>
            </form>
            <button className="link" disabled={!!loading} onClick={newChat}>
              <Plus />
              新会话
            </button>
          </div>
        )}
        <div className="messages" ref={box}>
          {items.length === 0 && !loading && (
            <div className="empty">
              <Bot />
              <h2>想核对哪条测量规则？</h2>
              {multi
                ? '多轮问答支持接着上一轮追问，历史保存在本机。'
                : '每个问题独立检索，不写入会话历史。'}
              {managed ? <p className="small">问答检索全部文献。回答可能引用无关内容，请核对原文。</p> : <Examples select={setPrompt} />}
            </div>
          )}
          {items.map((item, i) => (
            <article key={i}>
              <div className="bubble">{item.question}</div>
              <div className="bot">
                <Bot />
                <div>
                  <Answer data={item} open={open} />
                </div>
              </div>
            </article>
          ))}
          {pending && <div className="bubble">{pending}</div>}
          {loading && <Busy text={loading} />}
        </div>
        <Notice text={error} />
        <form
          className="composer"
          onSubmit={(e) => {
            e.preventDefault()
            send()
          }}
        >
          <textarea
            rows="2"
            maxLength={400}
            placeholder="输入问题，按 Enter 发送"
            aria-label="提问内容"
            value={prompt}
            onChange={(e) => setPrompt(e.target.value)}
            disabled={!!loading}
            onKeyDown={(e) => {
              if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
                e.preventDefault()
                send()
              }
            }}
          />
          <button
            className="primary"
            disabled={!!loading || !prompt.trim() || (multi && session !== name)}
          >
            <SendHorizontal />
            发送
          </button>
        </form>
        {multi && name !== session && <p className="small">请先载入会话，或将会话名改回 {session}。</p>}
      </section>
    </>
  )
}
