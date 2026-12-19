import { useEffect, useState } from 'react'
import { ArrowLeft, ArrowRight, Check, FileText, FolderOpen, PencilLine, RefreshCw, Search, Trash2, Upload } from 'lucide-react'
import { Busy, Modal, Notice } from './shared'
import { request } from './client'

function groups(docs) {
  return [...new Set(docs.map((d) => d.collection))].sort()
}

export function ScopeFields({ docs, scope, onChange }) {
  const filtered = docs.filter((d) => !scope.collection || d.collection === scope.collection)
  return (
    <div className="docScope">
      <label>知识库
        <select aria-label="知识库" value={scope.collection} onChange={(e) => onChange({ collection: e.target.value, source: '' })}>
          <option value="">全部知识库</option>
          {groups(docs).map((g) => <option key={g}>{g}</option>)}
        </select>
      </label>
      <label>文献来源
        <select aria-label="文献来源" value={scope.source} onChange={(e) => onChange({ ...scope, source: e.target.value })}>
          <option value="">全部文献</option>
          {filtered.map((d) => <option key={d.id} value={d.id}>{d.title}</option>)}
        </select>
      </label>
    </div>
  )
}

const actions = { add: '上传 PDF', edit: '编辑信息', replace: '替换 PDF', remove: '删除文献' }
const methods = { add: 'POST', replace: 'PUT', edit: 'PATCH', remove: 'DELETE' }
const fields = [
  ['title', '文献标题', 300], ['collection', '知识库', 64], ['kind', '资料类型', 64],
  ['organization', '发布机构', 240], ['year', '出版年份', 4], ['language', '语言', 40],
  ['doi', 'DOI', 200], ['note', '备注', 1000],
]

function Editor({ mode, doc, docs, group, close, done }) {
  const isNew = mode === 'add'
  const picking = isNew || mode === 'replace'
  const [values, setValues] = useState(() => isNew
    ? { collection: group || groups(docs)[0] || '默认知识库', kind: '其他' }
    : Object.fromEntries(fields.map(([key]) => [key, doc[key] ?? ''])))
  const [file, setFile] = useState()
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  function choose(e) {
    const f = e.target.files[0]
    setFile(f)
    setError('')
    if (isNew && f && (!values.title || values.title === file?.name.replace(/\.pdf$/i, '')))
      setValues({ ...values, title: f.name.replace(/\.pdf$/i, '') })
  }
  async function submit(event) {
    event.preventDefault()
    if (busy) return
    if (picking && (!file || !/\.pdf$/i.test(file.name) || file.size > 24 * 1024 * 1024))
      return setError('请选择不超过 24 MiB 的 PDF。')
    const meta = { ...values, year: values.year ? Number(values.year) : null }
    let body
    if (picking) {
      body = new FormData()
      body.set('file', file)
      if (isNew) body.set('metadata', JSON.stringify(meta))
    } else if (mode === 'edit') body = meta
    setBusy(true)
    setError('')
    try {
      const result = await request('/documents' + (isNew ? '' : '/' + doc.id), body, methods[mode])
      await done(result, mode)
    } catch (err) {
      setError(err.message)
      setBusy(false)
    }
  }
  return (
    <Modal title={actions[mode]} close={() => { if (!busy) close() }}>
      <form className="docForm" onSubmit={submit}>
        {!isNew && <p className="docTarget">{doc.title}</p>}
        {mode === 'remove' && <p>这份文献将退出检索，原文件会移入资料目录下的 .versions 文件夹。其他文献不受影响。</p>}
        {mode === 'replace' && <p>沿用现有文件名和文献信息。原 PDF 会归档，请核对新版本的年份和备注。</p>}
        {picking && <label className="pickPDF"><Upload />{file?.name || '选择本机 PDF'}
          <input type="file" aria-label="选择本机 PDF" accept=".pdf,application/pdf" required onChange={choose} />
        </label>}
        {picking && <small>只导入可信且有权使用的文字版资料。单份最多 24 MiB、500 页。</small>}
        {(isNew || mode === 'edit') && <div className="docGrid">
          {fields.map(([key, label, max]) => (
            <label key={key} className={['title','note','doi'].includes(key) ? 'wide' : ''}>{label}
              <input required={['title','collection','kind'].includes(key)} maxLength={max}
                list={key === 'collection' ? 'groupOptions' : key === 'kind' ? 'kindOptions' : undefined}
                type={key === 'year' ? 'number' : 'text'} min={key === 'year' ? 1000 : undefined}
                max={key === 'year' ? 2999 : undefined}
                value={values[key] ?? ''} onChange={(e) => setValues({ ...values, [key]: e.target.value })} />
            </label>
          ))}
          <datalist id="groupOptions">{groups(docs).map((g) => <option key={g}>{g}</option>)}</datalist>
          <datalist id="kindOptions">{[...new Set([...docs.map((d) => d.kind), '指南', '共识', '论文', '报告模板', '其他'])].map((k) => <option key={k}>{k}</option>)}</datalist>
        </div>}
        {isNew && <small>在知识库一栏输入新名称，即可建立分组。</small>}
        <Notice text={error} />
        {busy && <Busy text={picking ? '正在解析文献并更新索引' : '正在保存'} />}
        <div className="docButtons">
          <button type="button" disabled={busy} className="secondary" onClick={close}>取消</button>
          <button className={'primary' + (mode === 'remove' ? ' danger' : '')} disabled={busy}>
            {{ add: '确认入库', edit: '保存修改', replace: '确认替换', remove: '确认删除' }[mode]}
          </button>
        </div>
      </form>
    </Modal>
  )
}

function Passages({ doc }) {
  const [page, setPage] = useState('')
  const [offset, setOffset] = useState(0)
  const [result, setResult] = useState()
  const [error, setError] = useState('')
  useEffect(() => {
    let active = true
    setResult(null)
    setError('')
    request('/documents/' + doc.id + '/chunks?offset=' + offset + (page ? '&page=' + page : ''))
      .then((data) => { if (active) setResult(data) })
      .catch((e) => { if (active) setError(e.message) })
    return () => { active = false }
  }, [doc.id, page, offset])
  return (
    <div className="passages">
      <div className="row">
        <select aria-label="筛选页码" value={page} onChange={(e) => { setPage(e.target.value); setOffset(0) }}>
          <option value="">全部页码</option>
          {Array.from({ length: doc.pages }, (_, i) => <option key={i} value={i+1}>第 {i+1} 页</option>)}
        </select>
        {result && <div className="docPager">
          <button aria-label="上一组" disabled={!offset} onClick={() => setOffset(offset-8)}><ArrowLeft /></button>
          {result.total ? (offset+1)+'–'+(offset+result.chunks.length) : '0'} / {result.total}
          <button aria-label="下一组" disabled={offset+8>=result.total} onClick={() => setOffset(offset+8)}><ArrowRight /></button>
        </div>}
      </div>
      <Notice text={error} />
      {!result && !error && <Busy text="读取片段" />}
      {result?.total === 0 && <p className="small">本页没有可提取的文字。</p>}
      <div className="chunkScroll" key={page + ':' + offset}>
        {result?.chunks.map((c) => <article key={c.evidence_id}>
          <strong>第 {c.page} 页</strong><small>字符 {c.start}–{c.end}</small>
          <p>{c.text}</p>
        </article>)}
      </div>
    </div>
  )
}

function Detail({ doc, edit, narrow }) {
  const [view, setView] = useState('info')
  return (
    <section className="card docDetail">
      <div className="row"><h2><FileText />文献详情</h2>
        <button className="link" onClick={() => edit('edit')}><PencilLine />编辑信息</button>
      </div>
      <div className="docBody">
        <h3>{doc.title}</h3><p className="small">{doc.file}</p>
        <div className="docTabs">
          <button aria-pressed={view === 'info'} onClick={() => setView('info')}>基本信息</button>
          <button aria-pressed={view === 'text'} onClick={() => setView('text')}>知识片段 · {doc.chunks}</button>
        </div>
        {view === 'info' ? <>
          <dl>{[...fields.slice(1,-1).map(([k,l]) => [l,doc[k]]),
            ['文字提取', (doc.pages-doc.empty_pages.length)+' / '+doc.pages+' 页'],
            ['向量索引', doc.vectors+' / '+doc.chunks+' 个片段']].map(([key,value]) =>
              <div key={key}><dt>{key}</dt><dd>{value || '未登记'}</dd></div>)}</dl>
          {!!doc.empty_pages.length && <p className="docNote">无文字页　{doc.empty_pages.join('、')}</p>}
          {doc.note && <p className="docNote">{doc.note}</p>}
          <details><summary>文件指纹 · SHA-256</summary><code>{doc.id}</code></details>
        </> : <Passages doc={doc}/>}
        <button className="primary docSearch" onClick={() => narrow({collection:doc.collection, source:doc.id})}><Search />在此文献中检索</button>
        <div className="row docBottom">
          <button onClick={() => edit('replace')}><RefreshCw />替换 PDF</button>
          <button className="remove" onClick={() => edit('remove')}><Trash2 />删除文献</button>
        </div>
      </div>
    </section>
  )
}

export default function Documents({ catalog, refresh, catalogError, narrow, setScope }) {
  const docs = catalog?.documents || []
  const [filter, setFilter] = useState('')
  const [group, setGroup] = useState('')
  const [selected, setSelected] = useState('')
  const [mode, edit] = useState('')
  const [success, setSuccess] = useState('')
  const visible = docs.filter((d) => (!group || group === d.collection) &&
    [d.title, d.file, d.organization, d.kind, d.year, d.doi].join(' ').toLowerCase().includes(filter.trim().toLowerCase()))
  const doc = visible.find((d) => d.id === selected) || visible[0]
  const total = (field) => docs.reduce((a,d) => a + d[field], 0).toLocaleString()
  async function done(result, action) {
    await refresh()
    setScope({ collection: '', source: '' })
    edit('')
    setFilter('')
    setGroup('')
    setSelected(result.id || '')
    setSuccess(({add:'已入库',edit:'已保存文献信息',replace:'已替换，旧文件已归档',remove:'已移出索引，原文件已归档'})[action] +
      (result.encoded ? ' · 新增 ' + result.encoded + ' 个向量' : ''))
  }
  return <>
    <div className="intro">
      <div><h1>文献管理</h1><p>共 {docs.length} 份文献 · {total('pages')} 页 · {total('chunks')} 个知识片段</p></div>
      <button className="primary" onClick={() => edit('add')}><Upload />上传 PDF</button>
    </div>
    <Notice text={catalogError} />
    {success && <div className="docSuccess" role="status"><Check />{success}<button onClick={() => setSuccess('')}>关闭</button></div>}
    {!catalog && !catalogError && <Busy text="读取文献目录" />}
    {catalog && <div className="docLayout">
      <section className="card docList">
        <div className="docTools">
          <label><Search /><input placeholder="搜索标题、机构、类型或年份" aria-label="查找文献" value={filter} onChange={(e) => setFilter(e.target.value)} /></label>
          <select aria-label="筛选知识库" value={group} onChange={(e) => setGroup(e.target.value)}>
            <option value="">全部知识库</option>
            {groups(docs).map((g) => <option key={g}>{g}</option>)}
          </select>
          <button className="secondary" onClick={refresh} title="刷新目录" aria-label="刷新目录"><RefreshCw /></button>
        </div>
        {!visible.length && <div className="empty"><FolderOpen />{docs.length ? '没有匹配的文献' : '上传第一份 PDF，开始建立知识库'}</div>}
        {visible.map((d) => <button className="docItem" key={d.id} aria-pressed={doc.id === d.id}
            onClick={() => setSelected(d.id)}>
          <span className="docIcon"><FileText /></span>
          <span className="docText"><strong>{d.title}</strong>
            <span>{[d.collection,d.kind,d.year,d.pages+' 页',d.chunks+' 个片段'].filter(Boolean).join(' · ')}</span>
          </span>
          <span className={'docState' + (d.empty_pages.length ? ' partial' : '')}>
            {d.empty_pages.length ? (d.chunks ? '部分提取' : '无文字') : '已解析'}
          </span>
        </button>)}
      </section>
      {doc && <Detail key={doc.id} doc={doc} edit={edit} narrow={narrow} />}
    </div>}
    {mode && <Editor mode={mode} doc={doc} docs={docs} group={group} close={() => edit('')} done={done} />}
  </>
}
