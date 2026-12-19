import { useEffect, useRef, useState } from 'react'
import { ChevronRight, Download, Search, ListChecks, X } from 'lucide-react'
import { Consent } from './Knowledge'
import { Answer, Busy, Notice, Supplementary } from './shared'
import { request, streamQA } from './client'
import { baselineChange, counts, foldedReference, refusalReason, scoreAnswer, verdict } from './scoring'
import './benchmark.css'

const pct = n => n == null ? '—' : (n * 100).toFixed(1).replace(/\.0$/, '') + '%'
const seconds = ms => (ms / 1000).toFixed(2) + ' 秒'
const names = { BM25: 'BM25 关键词', Vector: '向量检索', RRF: 'RRF 混合检索', 'RRF+Rerank': '混合检索 + 重排' }

function Tables({ data, positives }) {
  return <div className="evalTables">
    <section className="card">
      <h2><Search />检索表现 <small>前 {data.k} 个片段 · {positives} 道有依据题</small></h2>
      <div className="tableScroll"><table>
        <thead><tr><th>方案</th><th>页召回率</th><th>短语齐全</th><th>MRR</th><th>中位耗时</th></tr></thead>
        <tbody>{Object.entries(data.retrieval).map(([method, m]) =>
          <tr key={method}><th>{names[method] || method}</th><td>{pct(m.recall)}</td><td>{pct(m.phrases)}</td>
            <td>{m.rr.toFixed(3)}</td><td>{m.median_ms.toFixed(1)} ms</td></tr>)}</tbody>
      </table></div>
    </section>
    <section className="card">
      <h2><ListChecks />本地问答 <small>单轮 · 严格模式</small></h2>
      <div className="tableScroll"><table>
        <thead><tr><th>方案</th><th>页齐全</th><th>页完全匹配</th><th>短语齐全</th><th>误答</th><th>异常</th></tr></thead>
        <tbody>{Object.entries(data.local).map(([method, m]) =>
          <tr key={method}><th>{method}</th><td>{pct(m.full_coverage_rate)}</td>
            <td>{pct(m.exact_pages_rate)}</td><td>{pct(m.all_phrases_rate)}</td>
            <td className={m.false_answers ? 'warn' : ''}>{m.false_answers}</td><td>{m.errors}</td></tr>)}</tbody>
      </table></div>
      <div className="evalMeta">{Object.entries(data.local).map(([method, m]) =>
        <p key={method}><b>{method}</b> 中位 {seconds(m.median_ms)} · 共 {m.total_tokens.toLocaleString()} tokens</p>)}</div>
    </section>
  </div>
}

const groups = { regression: '回归题', development: '调试题', holdout: '独立验证题' }

function Refusals({ rows, compare }) {
  return <div className="evalRefusals">
    {['BM25', 'RRF'].map(name => {
      const m = counts(rows, name)
      const changes = compare && baselineChange(rows, name)
      const exact = rows.filter(row => row.scores[name].exact_pages).length
      const before = compare && rows.filter(row => row.baseline[name].exact_pages).length
      return <div key={name}>
        <b>{name}</b>
        {!!m.positives && <span>页完全匹配 {compare && `${before} → `}{exact}/{m.positives}</span>}
        <span>正确拒答 <b>{m.negatives ? m.rejected + '/' + m.negatives : '—'}</b></span>
        <span className={m.wrong ? 'warn' : ''}>误答 {m.wrong}</span>
        <span className={m.missed ? 'warn' : ''}>误拒 {m.positives ? m.missed + '/' + m.positives : '—'}</span>
        <span>异常 {compare && `基线 ${changes.errors} → `}{m.errors}</span>
        {compare && <span>已消除异常 {changes.resolved}</span>}
        {compare && <span className={changes.newWrong ? 'warn' : ''}>新增误答 {changes.newWrong}</span>}
        {rows.some(row => row.scores[name].model_called !== undefined) && <span>未调用模型 {m.skipped}</span>}
      </div>
    })}
  </div>
}

function Badge({ score }) {
  const good = score && (score.outcome === 'correct_refusal' || (score.full_coverage && score.all_phrases))
  return <span className={'evalTag ' + (!score ? '' : good ? 'pass' : 'fail')}>{verdict(score)}</span>
}

function Details({ row, open, cloud }) {
  return <div className="evalDetail">
    <div className="evalRefs">
      <div><strong>标注依据</strong>
        <p>{row.relevant.join('、') || '库外问题，应拒答'}</p>
        {row.phrases.length > 0 && <p>关键短语　{row.phrases.join(' · ')}</p>}
      </div>
      {Object.entries(row.scores).map(([name, item]) =>
        <div key={name}><strong>{name} · {seconds(item.ms)}</strong>
          {row.baseline && <p>基线 {verdict(row.baseline[name])} → 本次 {verdict(item)}<br />
            输出 token　{row.baseline[name].completion_tokens ?? '—'} → {item.usage?.completion_tokens ?? '—'}</p>}
          <p>{item.cited.join('、') || refusalReason(item.reason) || item.reason || '无引用'}</p>
          {item.model_called === false && <p>本地预检已拒答，未调用模型。</p>}
          {item.missing_phrases?.length > 0 && <p className="warn">缺少　{item.missing_phrases.join(' · ')}</p>}
          <div className="links">{item.evidence_ids.map((id, i) =>
            <button key={id} className="link" onClick={() => open(id)}>原文 {i+1} ↗</button>)}</div>
          <Supplementary items={item.supplementary} open={open} />
        </div>)}
    </div>
    <details><summary>查看四种方案的检索排名</summary>
      {Object.entries(row.ranked).map(([name, pages]) =>
        <p key={name}><b>{name}</b>　{pages.join(' → ') || '无候选'}</p>)}
    </details>
    {cloud && <div className="evalCloud"><strong>DeepSeek 路径 · {verdict(cloud.score)}</strong>
      <Answer data={cloud.result} open={open} /></div>}
  </div>
}

export default function Benchmark({ open }) {
  const [data, setData] = useState(null)
  const [error, setError] = useState('')
  const [active, setActive] = useState(null)
  const [cloud, setCloud] = useState({})
  const [preview, setPreview] = useState(null)
  const [busy, setBusy] = useState('')
  const [filter, setFilter] = useState('all')
  const [group, setGroup] = useState('all')
  const job = useRef()
  useEffect(() => {
    request('/qa/benchmark').then(setData).catch(e => setError(e.message))
    return () => job.current?.abort()
  }, [])
  if (!data) return error ? <Notice text={error} /> : <Busy text="正在载入评测报告" />
  const positives = data.cases.filter(row => row.relevant.length).length
  const completed = Object.keys(cloud).length
  const compare = data.cases.every(row => row.baseline)
  const focused = data.cases.some(row => row.scores.BM25.supplementary)
  const subset = data.cases.filter(row => group === 'all' || row.group === group)
  const visible = subset.filter(row => {
    if (filter === 'out') return !row.relevant.length
    if (filter === 'previous') return Object.values(row.baseline).some(item => item.outcome === 'error')
    if (filter === 'newWrong') return Object.keys(row.scores).some(name =>
      row.baseline[name].outcome !== 'false_answer' && row.scores[name].outcome === 'false_answer')
    if (filter === 'in') return row.relevant.length
    if (filter === 'multi') return row.relevant.length > 1
    if (filter === 'folded') return Object.values(row.scores).some(item => item.supplementary?.length)
    if (filter === 'lost') return foldedReference(row)
    if (filter === 'diff') return verdict(row.scores.BM25) !== verdict(row.scores.RRF)
    if (filter === 'review') return Object.values(row.scores).some(item =>
      ['false_answer', 'false_refusal', 'error'].includes(item.outcome))
    return true
  })
  async function run(index, key = '') {
    if (busy) return
    const row = data.cases[index]
    const body = { provider: 'deepseek', question: row.query, k: data.k }
    setError('')
    setActive(index)
    setBusy('正在本机检索')
    try {
      if (!preview) {
        const info = await request('/qa/preview', body, 'POST')
        if (!info.offline) {
          setPreview({ index, info })
          return
        }
      } else {
        body.confirmation = preview.info.confirmation
        setPreview(null)
      }
      job.current = new AbortController()
      const result = await streamQA(body, key, job.current.signal, (kind, text) => {
        if (kind === 'status') setBusy(text)
      })
      const score = scoreAnswer(row, result, data.documents)
      setCloud(prev => ({ ...prev, [index]: { score, result } }))
    } catch (e) {
      setError(e.name === 'AbortError' ? '已停止接收。' : e.message)
    } finally {
      job.current = null
      setBusy('')
    }
  }
  function download() {
    const scores = data.cases.map((_, i) => ({ number: i+1, score: cloud[i]?.score ?? null }))
    const url = URL.createObjectURL(new Blob([JSON.stringify({ dataset: data.dataset, scores }, null, 2)],
      { type: 'application/json' }))
    const a = document.createElement('a')
    a.href = url
    a.download = 'evaluation-' + data.dataset.slice(0, 8) + '.json'
    a.click()
    setTimeout(() => URL.revokeObjectURL(url), 1000)
  }
  return <div className="evaluation">
    <div className="intro">
      <div><h1>问答评测</h1>
        <p>{Object.keys(data.documents).length} 份文献 · {positives} 道有依据题 · {data.cases.length - positives} 道库外题</p></div>
      <button className="secondary" disabled={!completed} onClick={download}><Download />导出对照结果 ({completed})</button>
    </div>
    <Tables data={data} positives={positives} />
    <p className="evalNote">页齐全表示主引用覆盖所有标注页，完全匹配还要求没有多引页。补充来源不参与计分。命中标注文字仍需核对上下文。</p>
    <section className="card evalCases">
      <div className="row evalControls"><h2>逐题核对 · {visible.length} 题</h2>
        {data.cases.some(row => row.group) &&
          <select aria-label="题组" disabled={!!busy} value={group} onChange={e => setGroup(e.target.value)}>
            <option value="all">全部题组</option>
            {Object.entries(groups).filter(([key]) => data.cases.some(row => row.group === key))
              .map(([key, label]) => <option value={key} key={key}>{label}</option>)}
          </select>}
        <select aria-label="筛选题目" disabled={!!busy} value={filter} onChange={e => setFilter(e.target.value)}>
          <option value="all">全部题目</option><option value="in">有依据题</option>
          <option value="out">库外题</option><option value="diff">两种本地结果不同</option>
          <option value="review">误答、误拒与异常</option>
          <option value="multi">多页标注题</option>
          {focused && <option value="folded">含补充来源</option>}
          {focused && <option value="lost">标注页被折叠</option>}
          {compare && <option value="previous">基线异常题</option>}
          {compare && <option value="newWrong">新增误答题</option>}
        </select>
      </div>
      <Refusals rows={visible} compare={compare} />
      {!visible.length && <p className="small">当前筛选条件下没有题目。</p>}
      <p className="small">以上拒答统计随筛选更新。展开查看原文。DeepSeek 先在本机核对候选，依据不足时直接拒答，其余逐题确认后发送。刷新前请导出对照结果。</p>
      <div className="evalLine evalHead"><span>问题</span><span>BM25</span><span>RRF</span><span>DeepSeek</span><span>操作</span></div>
      {data.cases.map((row, i) => {
        if (!visible.includes(row)) return null
        return <article key={i}>
          <div className="evalLine">
            <button className="evalQuestion" aria-expanded={active === i} disabled={!!busy}
              onClick={() => { setActive(active === i ? null : i); setError('') }}>
              <ChevronRight /><small>{String(i+1).padStart(2, '0')}</small>{row.query}</button>
            <Badge score={row.scores.BM25} /><Badge score={row.scores.RRF} /><Badge score={cloud[i]?.score} />
            <button className="link" disabled={!!busy} onClick={() => run(i)}>{cloud[i] ? '再测' : '预览'} ↗</button>
          </div>
          {active === i && <>
            {busy && <div className="row"><Busy text={busy} />{job.current && <button onClick={() => job.current.abort()}><X />停止接收</button>}</div>}
            <Notice text={error} />
            <Details row={row} open={open} cloud={cloud[i]} />
          </>}
        </article>
      })}
    </section>
    {preview && <Consent preview={preview.info} close={() => setPreview(null)} saved="" remember={false}
      confirm={key => run(preview.index, key)} />}
  </div>
}
