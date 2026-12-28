import {useEffect,useRef,useState} from 'react'
import {request} from './client'

export function ScanImport({disabled,accept,label='加入病例资料',title='报告'}) {
  const job=useRef()
  const [busy,wait]=useState(false)
  const [error,warn]=useState('')
  const [draft,edit]=useState(null)
  const [verified,verify]=useState(false)
  useEffect(()=>()=>job.current?.abort(),[])
  function clear() {
    job.current?.abort()
    edit(null)
    verify(false)
    warn('')
    wait(false)
  }
  async function read(file) {
    clear()
    if (!file.size || file.size>6*1024**2) return warn('请选择不超过 6 MiB 的非空文件。')
    const form=new FormData()
    form.append('file',file)
    const controller=job.current=new AbortController()
    wait(true)
    try {
      const result=await request('/reports/scan',form,'POST',controller.signal)
      if (!controller.signal.aborted) edit(result)
    } catch(err) {
      if (!controller.signal.aborted) warn(err.message)
    } finally {
      if (!controller.signal.aborted) wait(false)
    }
  }
  return <details className="case-supplement">
    <summary>从扫描件识别文字（本机 OCR）{draft && ' · 待核对'}</summary>
    <small>仅限脱敏报告，支持 1–12 页 PDF 或单张 JPG、PNG、TIFF，最大 6 MiB。请另开原件逐页核对。</small>
    <input aria-label={title+'扫描件'} type="file" accept=".pdf,.png,.jpg,.jpeg,.tiff,.tif" disabled={disabled || busy}
      onChange={e=>{const file=e.target.files[0];e.target.value='';if(file) read(file)}}/>
    {error && <p role="alert">{error}</p>}
    {busy && <p role="status">正在本机识别文字…</p>}
    {draft && <>
      <small>{draft.engine} · 共 {draft.pages} 页 · 仅核对后的文字会加入，扫描原件不会保存。</small>
      <textarea rows={6} aria-label={title+'识别草稿'} value={draft.text} maxLength={24000}
        onChange={e=>{verify(false);edit({...draft,text:e.target.value})}}/>
      <label className="case-confirm"><input type="checkbox" checked={verified} onChange={e=>verify(e.target.checked)}/>
        已对照原件核实编号、日期、侧别、数值及单位，确认已脱敏</label>
      <button className="primary" type="button" disabled={disabled || !draft.text.trim() || !verified}
        onClick={()=>{accept(draft.text);clear()}}>{label}</button>
    </>}
    {(busy || draft) && <button type="button" className="link" onClick={clear}>放弃识别</button>}
  </details>
}
