import { useState } from 'react'
import { Download } from 'lucide-react'
import { Modal } from './shared'
import { ScopeFields } from './Documents'

export function newSession() {
  return 'chat-' + crypto.randomUUID()
}

export function initialOptions() {
  let session
  try { session = sessionStorage.getItem('assistant-session') } catch { /* optional */ }
  return {session:session || newSession(), provider:'local',scope:{collection:'',source:''}}
}

export function remember({session,provider,scope}) {
  try {
    if (session && provider === 'local' && !scope.source && !scope.collection) {
      sessionStorage.setItem('assistant-session',session)
    } else sessionStorage.removeItem('assistant-session')
    const known = sessionStorage.getItem('med-sessions')?.split(',') || []
    if (session) sessionStorage.setItem('med-sessions',[session,...known.filter(k=>k!==session)].slice(0,20).join(','))
  } catch { /* optional */ }
}

export function Options({options,managed,docs,close,apply}) {
  const [scope,setScope] = useState(options.scope)
  const [provider,setProvider] = useState(options.provider)
  const [session,setSession] = useState(options.session || newSession())
  const [multi,setMulti] = useState(!!options.session)
  let recent = []
  try { recent = sessionStorage.getItem('med-sessions')?.split(',') || [] } catch { /* optional */ }
  return <Modal title="对话设置" close={close}>
    <form className="task-form" onSubmit={event => {
      event.preventDefault()
      apply({scope,provider,session:multi ? session.trim() : ''})
    }}>
      {managed && <>
        <label>文献问答模型
          <select value={provider} onChange={e=>setProvider(e.target.value)}>
            <option value="local">本地模型</option>
            <option value="deepseek">DeepSeek · 逐轮确认</option>
          </select>
        </label>
        <ScopeFields docs={docs} scope={scope} onChange={setScope} />
      </>}
      <div className="segmented">
        <button type="button" aria-pressed={multi} onClick={()=>setMulti(true)}>多轮问答</button>
        <button type="button" aria-pressed={!multi} onClick={()=>setMulti(false)}>单次问答</button>
      </div>
      {multi && <label>会话名
        <input required maxLength={64} value={session} onChange={e=>setSession(e.target.value)} list="recent-qa" />
        <datalist id="recent-qa">{[...new Set(['workbench',...recent])].map(k=><option key={k}>{k}</option>)}</datalist>
      </label>}
      <p className="small">多轮文献问答按模型、文献范围和会话名保存在本机服务中，可输入已有会话名继续。附件分析始终使用本机工具。</p>
      <button className="primary">{multi ? '载入会话' : '应用设置'}</button>
    </form>
  </Modal>
}

export function DraftReview({value}) {
  const [selected,setSelected] = useState([])
  const [confirmed,setConfirmed] = useState(false)
  function download() {
    const body = ['影像观察草稿 · 仅供研究',value.message,...selected.map((ref,i) =>
      '背景原文 [' + (i+1) + '] · 第 ' + ref.page + ' 页\n' + ref.text + '\n证据编号 ' + ref.id)].join('\n\n')
    const a = document.createElement('a')
    a.href = URL.createObjectURL(new Blob(['\ufeff',body],{type:'text/plain;charset=utf-8'}))
    a.download = '影像观察草稿.txt'
    a.click()
    setTimeout(()=>URL.revokeObjectURL(a.href),1000)
  }
  return <div className="draft-review">
    {!!value.refs.length && <details>
      <summary>核对并附上背景原文（已选 {selected.length}）</summary>
      {value.refs.map(ref => <label key={ref.id}>
        <input type="checkbox" checked={selected.includes(ref)} onChange={e=>{
          setSelected(e.target.checked ? [...selected,ref] : selected.filter(r=>r!==ref))
          setConfirmed(false)
        }} />
        第 {ref.page} 页 · {ref.text}
      </label>)}
    </details>}
    <label><input type="checkbox" checked={confirmed} onChange={e=>setConfirmed(e.target.checked)} />
      我已核对轮廓、读数及引用</label>
    <button className="link" disabled={!confirmed} onClick={download}><Download />导出观察草稿</button>
  </div>
}
