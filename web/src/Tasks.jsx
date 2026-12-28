import { useEffect, useState } from 'react'
import { Archive, BookOpenText, Image, MessagesSquare, Save, Trash2 } from 'lucide-react'
import { Answer, Modal, Notice } from './shared'
import { deleteTask, listTasks, readVersion, saveVersion, selectVersion } from './taskStore'
import './tasks.css'
import {CaseReading} from './CaseMemory.jsx'

const kinds = {
  case: ['会诊病例', Archive],
  assistant: ['助手记录', MessagesSquare, '任务文字、工具执行状态、文字结果和引用编号，不含附件与轮廓。影像可另在超声原图保存'],
  chat: ['文献问答', MessagesSquare, '当前会话最近 20 轮或最近一次单次问答、引用编号和检索范围'],
  library: ['知识检索', BookOpenText, '检索词、检索范围和当前命中片段'],
  ultrasound: ['超声分析', Image, '原图文件、选区、分割和手工修正、量距、标定及已有观察草稿'],
}
const format = time => new Date(time).toLocaleString('zh-CN', {hour12:false})
const unavailable = '无法访问任务历史，请检查浏览器的本地存储权限。'

function containsKey(title, note, data) {
  const {items, question, hits, scope, source, draft} = data
  return /\bsk-[a-z0-9_-]{12,}/i.test(JSON.stringify({title, note, items, question, hits, scope, source, draft}))
}

export function SaveTask({kind, initial, disabled, snapshot}) {
  const [version, setVersion] = useState(initial)
  const [show, setShow] = useState(false)
  const [error, setError] = useState('')
  const [saving, setSaving] = useState(false)
  async function save(event) {
    event.preventDefault()
    if (saving || disabled) return
    const form = new FormData(event.currentTarget)
    const title = version?.title || form.get('title').trim()
    const note = form.get('note').trim()
    if (!title) return setError('请输入脱敏的任务名称。')
    setSaving(true)
    setError('')
    try {
      const {data, summary} = await snapshot()
      if (containsKey(title, note, data)) {
        setError('内容中可能含有密钥，请移除后再保存。')
        return
      }
      const saved = await saveVersion({kind, id:version?.id || '', parent:version?.number,
        title, note, summary, data})
      setVersion(saved)
      setShow(false)
    } catch (err) {
      setError(err?.name === 'QuotaExceededError' ? '空间不足，未保存。请清理不再需要的任务。' :
        '保存失败，当前内容仍在本页。请检查浏览器存储权限和剩余空间。')
    } finally {
      setSaving(false)
    }
  }
  return <>
    <button className="link task-save" disabled={disabled} title={version?.title}
      onClick={() => {setError(''); setShow(true)}}>
      <Save />{version ? '另存版本 · V' + version.number : '保存任务'}
    </button>
    {show && <Modal title="保存任务" close={() => {if (!saving) setShow(false)}}>
      <form className="task-form" onSubmit={save}>
        {version ? <strong>{version.title} · 基于 V{version.number} 保存新版本</strong> :
          <label>任务名称<input name="title" required maxLength={64} autoComplete="off"
            placeholder="使用脱敏编号或简短主题" /></label>}
        <label>版本备注（选填）<input name="note" maxLength={120} autoComplete="off"
          placeholder="记录本次修改或选择原因" /></label>
        <p className="small">将保存{kinds[kind][2]}。仅保存在此浏览器的当前站点，清理站点数据后会丢失。
          请确认资料已脱敏，共用设备请勿保存。</p>
        <Notice text={error} />
        <button className="primary" disabled={saving || disabled}>{saving ? '保存中…' : '保存到本机'}</button>
      </form>
    </Modal>}
  </>
}

function Reading({task, open, follow}) {
  const {data, title, number} = task
  return <section className="task-reading">
    <h3>{title} · V{number}</h3>
    {data.session && <button className="link" onClick={() => follow(data)}>继续文献对话</button>}
    <p className="small">{data.scope.collection || '全部知识库'} · {data.source || '全部文献'}
      {data.provider && (data.provider === 'local' ? ' · 本地模型' : ' · DeepSeek')}</p>
    <p className="small">保存时的内容。引用从当前知识库回读，原文移除后可能无法打开。</p>
    {data.items ? data.items.map((item,i) => <article key={i}>
      <h3>{item.question}</h3>
      <Answer data={item} open={open} />
    </article>) : <>
      <h3>{data.question}</h3>
      {data.hits.map(hit => <article key={hit.evidence_id}>
        <button className="link" onClick={() => open(hit.evidence_id)}>
          {hit.sources.join(' · ')} · 第 {hit.page} 页 · 查看原文</button>
        <p>{hit.snippet}</p>
      </article>)}
    </>}
  </section>
}

export function Tasks({close, open, resume, follow}) {
  const [query,search]=useState('')
  const [tasks, setTasks] = useState(null)
  const [reading, setReading] = useState(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  async function refresh() {
    setTasks(await listTasks())
  }
  useEffect(() => { refresh().catch(() => setError(unavailable)) }, [])
  async function act(task, number, action) {
    if (busy) return
    setBusy(true)
    setError('')
    try {
      if (action === 'delete') {
        if (!window.confirm('删除「' + task.title + '」的所有本地版本？此操作无法撤销。')) return
        await deleteTask(task.id)
      } else if (action === 'select') {
        if (!await selectVersion(task.id, number)) setError('版本已删除。')
      } else {
        const data = await readVersion(task.id, number)
        if (!data) setError('这个版本已删除。')
        else {
          const version = {id:task.id, title:task.title, number, data, kind:task.kind, history:task.history}
          if (task.kind === 'ultrasound') resume(version)
          else setReading(version)
          return
        }
      }
      await refresh()
    } catch {
      setError(unavailable)
    } finally {
      setBusy(false)
    }
  }
  return <Modal title="任务历史" close={close}>
    <div className="task-list">
      <Notice text={error} />
      {reading ? <>
        <button className="link" onClick={() => setReading(null)}>← 返回全部任务</button>
        {reading.kind==='case'?<CaseReading version={reading} follow={follow}/>:<Reading task={reading} open={open} follow={follow} />}
      </> : <>
        <p className="small">仅显示主动保存在此浏览器的任务。删除不会清除已打开的内容、原始文件或服务端问答会话。</p>
        {!tasks && !error && <p>正在读取…</p>}
        {tasks?.length === 0 && <div className="empty"><Archive />暂无保存的任务
          <p>在智能助手、知识库或超声原图中点击「保存任务」。</p></div>}
        {!!tasks?.length && <input type="search" aria-label="筛选任务" value={query} onChange={e=>search(e.target.value)}
          placeholder="搜索名称、病例号或标签"/>}
        {tasks?.filter(t=>[t.title,...t.history.flatMap(v=>v.terms||[])].join(' ').toLowerCase()
          .includes(query.trim().toLowerCase())).map(task => {
          const [label, Icon] = kinds[task.kind]
          return <details key={task.id}>
            <summary><Icon /><span><b>{task.title}</b>
              <small>{label} · {task.history.length} 个版本 · {format(task.updated)}</small></span></summary>
            {task.history.slice().reverse().map(v => <div className="task-version" key={v.number}>
              <div><b>V{v.number}</b> {v.parent && '基于 V' + v.parent}　{v.note}
                <small>{v.summary} · {format(v.time)}</small></div>
              {task.kind === 'ultrasound' && (task.selected === v.number ? <strong>已采用</strong> :
                <button className="quiet" disabled={busy} onClick={() => act(task, v.number, 'select')}>设为采用</button>)}
              <button className="link" disabled={busy} onClick={() => act(task, v.number, 'open')}>
                {task.kind === 'ultrasound' ? '继续编辑' : '查看记录'}</button>
            </div>)}
            <button className="quiet" disabled={busy} onClick={() => act(task, null, 'delete')}><Trash2 />删除任务</button>
          </details>
        })}
      </>}
    </div>
  </Modal>
}
