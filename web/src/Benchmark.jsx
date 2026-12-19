import { useEffect, useRef, useState } from 'react'
import { ChevronRight, Download, Search, ListChecks, X } from 'lucide-react'
import { Consent } from './Knowledge'
import { Answer, Busy, Notice, PartChecks, Subqueries, Supplementary } from './shared'
import { request, streamQA } from './client'
import { baselineChange, counts, coverageCounts, foldedReference, holdoutCounts, partTotals, refusalReason, routeComparison, scoreAnswer, verdict } from './scoring'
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

const groups = { regression: '回归题', development: '调试题', holdout: '独立验证题',
  double: '双页题', triple: '三页题', cross: '跨文献题', exception: '否定与例外题' }

const validationGroups = { single: '单页题', multi: '多页题', unknown: '全无依据', mixed: '部分有依据' }
const isValidation = data => data.cases.every(row => row.group === 'holdout' && validationGroups[row.validation_group])

function Holdout({ data }) {
  return <section className="card holdout">
    <div className="evidenceCheck">
      <strong>独立验证 · 按题型核对</strong>
      <div className="tableScroll"><table>
        <thead><tr><th>检索方案</th>{Object.entries(validationGroups).map(([key, title]) =>
          <th key={key}>{title}<br />{['single','multi'].includes(key) ? '原文齐全' : '正确拒答'}</th>)}</tr></thead>
        <tbody>{['BM25', 'RRF'].map(method =>
          <tr key={method}><th>{method}</th>{Object.keys(validationGroups).map(group => {
            const { passed, total } = holdoutCounts(data.cases, method, group)
            return <td key={group}>{total ? passed + '/' + total : '—'}</td>
          })}</tr>)}</tbody>
      </table></div>
      <p>按全部验证题统计。前两列要求主引用包含每个标注页的目标原文。后两列按整题拒答计分，异常不算正确拒答。</p>
      <p>题集指纹 {data.dataset.slice(0, 12)} · 可在下方按题型查看具体结果。</p>
    </div>
  </section>
}

function RouteCheck({ rows, anchored }) {
  const positives = rows.filter(row => row.relevant.length && (!anchored || row.anchors))
  const keys = ['originalHits', 'routedHits', 'before', 'routed', 'final']
  return <div className="evidenceCheck routeCheck">
    <strong>分路检索对照 · {anchored ? '逐页原文齐全' : '标注页齐全'}</strong>
    <div className="tableScroll"><table>
      <thead><tr><th>方案</th><th>原检索</th><th>分路检索</th><th>原回答</th><th>仅拆解</th><th>新版回答</th></tr></thead>
      <tbody>{['BM25', 'RRF'].map(name => {
        const results = positives.map(row => routeComparison(row, name))
        return <tr key={name}><th>{name}</th>{keys.map(key =>
          <td key={key}>{results.length ? results.filter(item => item[key]).length + '/' + results.length : '—'}</td>)}</tr>
      })}</tbody>
    </table></div>
    <p>前两列核对检索候选，后三列核对最终引用。“仅拆解”保留原证据检查。只统计有依据题。</p>
  </div>
}

function PartComparison({ rows, anchored }) {
  return <div className="evidenceCheck partComparison">
    <strong>逐项选证对照 · {anchored ? '逐页原文齐全' : '标注页齐全'}</strong>
    <div className="tableScroll"><table>
      <thead><tr><th>方案</th><th>基线</th><th>本次</th><th>补查</th><th>额外调用</th><th>总调用</th></tr></thead>
      <tbody>{['BM25', 'RRF'].map(name => {
        const stats = partTotals(rows, name)
        return <tr key={name}><th>{name}</th>
          <td>{stats.total ? stats.before + '/' + stats.total : '—'}</td>
          <td>{stats.total ? stats.final + '/' + stats.total : '—'}</td>
          <td>{stats.lookups}</td><td>{stats.retries}</td><td>{stats.calls}</td></tr>
      })}</tbody>
    </table></div>
    <p>齐全率只统计有依据题。补查统计追加检索次数，额外调用统计首次生成后对子问题单独选证的次数。</p>
  </div>
}

function EvidenceCheck({ rows, verified }) {
  const stages = ['retrieved', 'first', 'selected', 'primary']
  return <div className="evidenceCheck">
    <strong>逐页原文核对</strong>
    <div className="tableScroll"><table>
      <thead><tr><th>方案</th><th>初始候选</th><th>仅留首条</th><th>{verified ? '合并后' : '折叠前'}</th><th>主引用</th></tr></thead>
      <tbody>{['BM25', 'RRF'].map(name => {
        const stats = coverageCounts(rows, name)
        return <tr key={name}><th>{name}</th>{stages.map(key =>
          <td key={key}>{stats.total ? <>
            <b>{stats[key]}/{stats.total} 题</b><br />{stats.hits[key]}/{stats.evidence} 条
          </> : '—'}</td>)}</tr>
      })}</tbody>
    </table></div>
    <p>上行统计集齐全部依据的题数，下行统计在指定页命中的原文条数。首条取校验后第一段。
      {verified ? '初始候选不含补查。逐项合并后保留每项所需的引用。' : '折叠前与主引用使用同一次生成结果。'}</p>
  </div>
}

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

function Badge({ score, row }) {
  const label = verdict(score, row)
  const good = ['正确拒答', '完全匹配', '含额外页'].includes(label)
  return <span className={'evalTag ' + (!score ? '' : good ? 'pass' : 'fail')}>{label}</span>
}

function Details({ row, open, cloud }) {
  return <div className="evalDetail">
    <Subqueries parts={row.subqueries} />
    <div className="evalRefs">
      <div><strong>标注依据</strong>
        {row.anchors ? row.relevant.map((key, i) =>
          <p key={key}><b>依据 {i+1}</b>　{key}<br />“{row.anchors[key]}”</p>) : <>
          <p>{row.relevant.join('、') || (row.validation_group === 'mixed' ? '只有部分依据，整题应拒答' : '库外问题，应拒答')}</p>
          {row.phrases.length > 0 && <p>关键短语　{row.phrases.join(' · ')}</p>}
        </>}
      </div>
      {Object.entries(row.scores).map(([name, item]) =>
        <div key={name}><strong>{name} · {seconds(item.ms)}</strong>
          {item.part_checks && <p>补查 {item.lookups} 次 · 模型调用 {item.model_calls} 次</p>}
          <PartChecks data={item} parts={row.subqueries} />
          {row.baseline && <p>基线 {verdict(row.baseline[name], row)}
            {item.split_only && <> → 仅拆解 {verdict(item.split_only, row)}</>} → 本次 {verdict(item, row)}<br />
            输出 token　{row.baseline[name].completion_tokens ?? '—'} → {item.usage?.completion_tokens ?? '—'}</p>}
          <p>{item.cited.join('、') || refusalReason(item.reason) || item.reason || '无引用'}</p>
          {item.coverage && row.relevant.map((key, i) => {
            const c = item.coverage
            const status = c.primary.matched.includes(key)
              ? (c.retrieved.matched.includes(key) ? '主引用命中' : '补查后命中')
              : c.selected.matched.includes(key) ? '已折叠'
              : c.retrieved.matched.includes(key) ? (item.model_called ? '候选命中，未进入回答' : '候选命中，预检拒答')
              : c.retrieved.pages.includes(key) ? '页码命中，未找到原文' : '未检索到该页'
            return <p key={key} className={c.primary.matched.includes(key) ? '' : 'warn'}>
              依据 {i+1} · {status}</p>
          })}
          {item.model_called === false && <p>本地预检已拒答，未调用模型。</p>}
          {item.missing_phrases?.length > 0 && <p className="warn">缺少　{item.missing_phrases.join(' · ')}</p>}
          <div className="links">{item.evidence_ids.map((id, i) =>
            <button key={id} className="link" onClick={() => open(id)}>
              原文 {[...new Set(item.part_checks?.map(check => check.source))][i] ?? i+1} ↗</button>)}</div>
          <Supplementary items={item.supplementary} open={open} />
        </div>)}
    </div>
    <details><summary>查看四种方案的检索排名</summary>
      {Object.entries(row.ranked).map(([name, pages]) =>
        <p key={name}><b>{name}</b>　{row.original_ranked && <>基线 {row.original_ranked[name].join(' → ') || '无候选'}<br />本次 </>}
          {pages.join(' → ') || '无候选'}</p>)}
    </details>
    {cloud && <div className="evalCloud"><strong>DeepSeek 路径 · {verdict(cloud.score)}</strong>
      <Answer data={cloud.result} open={open} /></div>}
  </div>
}

export default function Benchmark({ open }) {
  const [main, setData] = useState(null)
  const [report, setReport] = useState(0)
  const [error, setError] = useState('')
  const [active, setActive] = useState(null)
  const [results, setResults] = useState({})
  const [preview, setPreview] = useState(null)
  const [busy, setBusy] = useState('')
  const [filter, setFilter] = useState('all')
  const [group, setGroup] = useState('all')
  const job = useRef()
  useEffect(() => {
    request('/qa/benchmark').then(setData).catch(e => setError(e.message))
    return () => job.current?.abort()
  }, [])
  if (!main) return error ? <Notice text={error} /> : <Busy text="正在载入评测报告" />
  const reports = [main, ...(main.alternatives || [])]
  const data = reports[report]
  const cloud = results[report] || {}
  const anchored = data.cases.some(row => row.anchors)
  const positives = data.cases.filter(row => row.relevant.length).length
  const completed = Object.keys(cloud).length
  const compare = data.cases.every(row => row.baseline)
  const routed = compare && data.cases.every(row => row.original_ranked && row.scores.BM25.split_only)
  const verified = data.cases.every(row => row.scores.BM25.part_checks)
  const focused = data.cases.some(row => row.scores.BM25.supplementary)
  const validation = isValidation(data)
  const subset = data.cases.filter(row => group === 'all' || (validation ? row.validation_group : row.group) === group)
  const visible = subset.filter(row => {
    if (filter === 'out') return !row.relevant.length
    if (filter === 'split') return row.subqueries?.length
    if (filter === 'retry') return Object.values(row.scores).some(s => s.model_calls > 1)
    if (filter === 'lookup') return Object.values(row.scores).some(s => s.lookups > 0)
    if (filter === 'partial') return Object.values(row.scores).some(s => s.reason === 'partial_evidence')
    if (filter === 'detail') return Object.values(row.scores).some(s =>
      ['missing_attribute', 'missing_relation'].includes(s.reason))
    if (filter === 'gain' || filter === 'loss') return row.relevant.length && ['BM25', 'RRF'].some(name => {
      const { before, final } = routeComparison(row, name)
      return filter === 'gain' ? !before && final : before && !final
    })
    if (filter === 'previous') return Object.values(row.baseline).some(item => item.outcome === 'error')
    if (filter === 'newWrong') return Object.keys(row.scores).some(name =>
      row.baseline[name].outcome !== 'false_answer' && row.scores[name].outcome === 'false_answer')
    if (filter === 'in') return row.relevant.length
    if (filter === 'multi') return row.relevant.length > 1
    if (filter === 'folded') return Object.values(row.scores).some(item => item.supplementary?.length)
    if (filter === 'lost') return foldedReference(row)
    if (filter === 'diff') return verdict(row.scores.BM25, row) !== verdict(row.scores.RRF, row)
    if (filter === 'miss') return Object.values(row.scores).some(item =>
      item.coverage && item.coverage.retrieved.matched.length < row.relevant.length)
    if (filter === 'blocked') return Object.values(row.scores).some(item =>
      item.coverage && item.coverage.retrieved.matched.length === row.relevant.length &&
      item.coverage.primary.matched.length < row.relevant.length)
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
      setResults(prev => ({ ...prev, [report]: { ...prev[report], [index]: { score, result } } }))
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
        <p>{Object.keys(data.documents).length} 份文献 · {positives} 道有依据题 · {data.cases.length - positives} 道应拒答题</p></div>
      {reports.length > 1 && <select aria-label="评测报告" disabled={!!busy || !!preview} value={report}
        onChange={e => {
          setReport(Number(e.target.value))
          setGroup('all')
          setFilter('all')
          setActive(null)
          setError('')
        }}>
        {reports.map((item, i) => <option key={i} value={i}>
          {i+1} · {isValidation(item) ? '独立验证' : item.cases.some(row => row.anchors) ? '逐页原文评测' : '常规评测'}（{item.cases.length} 题）
        </option>)}
      </select>}
      <button className="secondary" disabled={!completed} onClick={download}><Download />导出对照结果 ({completed})</button>
    </div>
    {validation && <Holdout data={data} />}
    <Tables data={data} positives={positives} />
    <p className="evalNote">页齐全表示主引用覆盖所有标注页，完全匹配还要求没有多引页。补充来源不参与计分。命中标注文字仍需核对上下文。</p>
    <section className="card evalCases">
      <div className="row evalControls"><h2>逐题核对 · {visible.length} 题</h2>
        {data.cases.some(row => row.group) &&
          <select aria-label="题组" disabled={!!busy} value={group} onChange={e => setGroup(e.target.value)}>
            <option value="all">全部题组</option>
            {Object.entries(validation ? validationGroups : groups)
              .filter(([key]) => data.cases.some(row => (validation ? row.validation_group : row.group) === key))
              .map(([key, label]) => <option value={key} key={key}>{label}</option>)}
          </select>}
        <select aria-label="筛选题目" disabled={!!busy} value={filter} onChange={e => setFilter(e.target.value)}>
          <option value="all">全部题目</option><option value="in">有依据题</option>
          <option value="out">应拒答题</option><option value="diff">两种本地结果不同</option>
          <option value="review">误答、误拒与异常</option>
          <option value="multi">多页标注题</option>
          {(routed || verified) && <option value="split">已拆解问题</option>}
          {verified && <option value="retry">重新选证</option>}
          {verified && <option value="lookup">已补查</option>}
          {verified && <option value="partial">子问题缺依据</option>}
          <option value="detail">缺少字段值或人物依据</option>
          {(routed || (verified && compare)) && <option value="gain">回答新增齐全</option>}
          {(routed || (verified && compare)) && <option value="loss">回答不再齐全</option>}
          {anchored && <option value="miss">候选原文不齐</option>}
          {anchored && <option value="blocked">候选齐全但回答缺依据</option>}
          {focused && <option value="folded">含补充来源</option>}
          {focused && <option value="lost">标注页被折叠</option>}
          {compare && <option value="previous">基线异常题</option>}
          {compare && <option value="newWrong">新增误答题</option>}
        </select>
      </div>
      <Refusals rows={visible} compare={compare} />
      {routed && <RouteCheck rows={visible} anchored={anchored} />}
      {verified && compare && <PartComparison rows={visible} anchored={anchored} />}
      {anchored && <EvidenceCheck rows={visible} verified={verified} />}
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
            <Badge score={row.scores.BM25} row={row} /><Badge score={row.scores.RRF} row={row} /><Badge score={cloud[i]?.score} />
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
