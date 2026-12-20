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
import { request, historyTurn, streamQA } from './client'
import { Answer, Busy, Notice, Modal } from './shared'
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
  return (
    <Modal title="确认发送至 DeepSeek" close={close}>
      <p>以下问题和原文片段将发送至 {preview.model}，可能产生费用。请先核对内容，勿发送个人信息或未获许可的资料。</p>
      <div className="qaPreview">
        <strong>{preview.data.question}</strong>
        {preview.data.evidence.map(({ id, text }) => <p key={id}>[{id}] {text}</p>)}
      </div>
      <form className="qaKey" onSubmit={(e) => {
        e.preventDefault()
        confirm(input.current.value.trim())
      }}>
        <label>DeepSeek API 密钥
          <input ref={input} type="password" required autoComplete="off" spellCheck={false}
            defaultValue={saved} pattern="[a-zA-Z0-9_\-]{16,160}" placeholder="只在本页临时使用" />
        </label>
        <p className="small">{remember ? '密钥仅用于鉴权，刷新页面或切回本地模型即可清除。多轮问题保存在本机。' : '本次只评测这一题，密钥用后即清除。参考页和评测标注留在本机。'}</p>
        <div className="row">
          <button type="button" className="quiet" onClick={close}>取消</button>
          <button className="primary">确认并发送</button>
        </div>
      </form>
    </Modal>
  )
}

export function Chat({ open, managed, catalog }) {
  const [provider, setProvider] = useState('local')
  const [filter, setFilter] = useState({ collection: '', source: '' })
  const docs = catalog?.documents || []
  const revision = JSON.stringify(docs.map(d => [d.id, d.collection]))
  const scope = managed ? filter : { collection: '', source: '' }
  const valid = !(scope.source || scope.collection) || docs.some(d =>
    (!scope.source || d.id === scope.source) && (!scope.collection || d.collection === scope.collection))
  return <Conversation key={JSON.stringify([managed, provider, scope, revision])}
    {...{ open, managed, provider, setProvider, docs, scope, setFilter, valid }} />
}

function Conversation({ open, managed, provider, setProvider, docs, scope, setFilter, valid }) {
  const [preview, setPreview] = useState(null)
  const [partial, setPartial] = useState('')
  const keyRef = useRef('')
  const controller = useRef(null)
  const cloud = managed && provider === 'deepseek'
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
    if (valid) load(known[0])
    return () => controller.current?.abort()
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
  }, [items, loading, partial])

  async function load(id) {
    if (!id.trim() || loading) return
    if (/^sk-[a-zA-Z0-9_-]{12,}$/.test(id.trim())) {
      setError('请勿将密钥填入会话名。')
      return
    }
    setLoading('正在回读会话')
    setError('')
    try {
      const data = await request(managed
        ? '/qa/history?' + new URLSearchParams({ ...scope, session: id.trim(), provider })
        : '/sessions/' + encodeURIComponent(id.trim()) + '/history?answers=true')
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
  async function send(approved) {
    const question = prompt.trim()
    if (!question || loading || !valid || (multi && session !== name)) return
    const body = { question, provider, ...scope, ...(multi ? { session } : {}) }
    setLoading('正在检索和核对原文')
    setPending(question)
    setError('')
    try {
      if (cloud && !approved) {
        const info = await request('/qa/preview', body, 'POST')
        if (!info.offline) {
          setPreview(info)
          return
        }
      }
      if (approved) body.confirmation = approved.confirmation
      setPrompt('')
      if (managed) controller.current = new AbortController()
      const data = managed
        ? await streamQA(body, keyRef.current, controller.current.signal, (event, text) => {
            if (event === 'delta') setPartial((prev) => prev + text + '\n')
            if (event === 'status') setLoading(text)
          })
        : await request('/' + mode, multi ? { question, session, plan: true }
          : { question, focus: true, verify_parts: true })
      const append = multi ? setTurns : setSingle
      append((list) => [...list, { ...data, question }].slice(-20))
    } catch (e) {
      setError(e.name === 'AbortError' ? '已停止接收，可重新载入会话核对记录。' : e.message)
      setPrompt(question)
    } finally {
      controller.current = null
      setPartial('')
      setLoading('')
      setPending('')
    }
  }
  return (
    <>
      <div className="intro">
        <div>
          <h1>智能问答</h1>
          <p>{managed ? cloud ? '先在本机检索，每次确认后才发送至 DeepSeek。' : '检索与回答均在本机完成。' : '基于本地手册提问，查看回答引用和工具调用过程。'}</p>
          {!!items.length && <SaveTask key={multi ? session : 'single-' + items.length}
            kind="chat" disabled={!!loading} snapshot={() => ({
              summary:multi ? items.length + ' 轮问答' : '单次问答',
              data:{scope, provider, source:docs.find(d => d.id === scope.source)?.title,
                items:(multi ? items : items.slice(-1)).map(({question, answer, status, citations,
                  supplementary, trace, subqueries, part_checks, reason}) =>
                  ({question, answer, status, citations, supplementary, trace, subqueries, part_checks, reason}))},
            })} />}
        </div>
        <div className="segmented">
          {[
            ['agent', cloud ? '多轮问答' : '多轮 Agent'],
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
      {managed && (
        <fieldset className="qaScope" disabled={!!loading}>
          <label>回答模型
            <select aria-label="回答模型" value={provider} onChange={e => setProvider(e.target.value)}>
              <option value="local">本地模型</option>
              <option value="deepseek">DeepSeek · 云端</option>
            </select>
          </label>
          {valid ? <ScopeFields docs={docs} scope={scope} onChange={setFilter} />
            : <button onClick={() => setFilter({ collection: '', source: '' })}>原范围已失效，重新选择</button>}
          {cloud && keyRef.current && <button className="quiet" onClick={() => {
            keyRef.current = ''
            setError('已清除本页密钥。')
          }}>清除密钥</button>}
        </fieldset>
      )}
      {preview && <Consent preview={preview} close={() => setPreview(null)} saved={keyRef.current}
        confirm={key => {
          keyRef.current = key
          setPreview(null)
          send(preview)
        }} />}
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
              <h2>{managed ? '想从文献中核对什么？' : '想核对哪条测量规则？'}</h2>
              {multi
                ? '多轮问答支持接着上一轮追问，历史保存在本机。'
                : '每个问题独立检索，不写入会话历史。'}
              {managed ? <p className="small">切换模型或文献范围会分开保存对话。请核对引用，仅供研究。</p> : <Examples select={setPrompt} />}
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
          {partial && <div className="qaPartial">{partial}</div>}
          {loading && <Busy text={loading} />}
          {loading && controller.current && <button className="quiet" onClick={() => controller.current?.abort()}>停止接收</button>}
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
            disabled={!valid || !!loading || !prompt.trim() || (multi && session !== name)}
          >
            <SendHorizontal />
            {cloud ? '预览' : '发送'}
          </button>
        </form>
        {multi && name !== session && <p className="small">请先载入会话，或将会话名改回 {session}。</p>}
      </section>
    </>
  )
}
