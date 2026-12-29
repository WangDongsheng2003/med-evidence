import {useEffect, useRef, useState} from 'react'
import {ImagePlus} from 'lucide-react'
import {Busy, Notice} from './shared'
import {Study} from './Study'
import {uploadStudy,closeStudy} from './studies'
import {request} from './client'
import {fingerprint,loadReviewImage,preview,reviewSources} from './imageReview.js'
import FrameReview from './FrameReview'
import './imageReview.css'

export default function ImageReview({data,payload,pictures=[],records,busy,change,inspect}) {
  const sources=reviewSources(data.items)
  const [open,toggle]=useState(!!pictures.length)
  const [current,setCurrent]=useState(null)
  const [study,pick]=useState(null)
  const [error,warn]=useState('')
  const [task,wait]=useState('')
  const pending=useRef()
  const photo=useRef()
  const volume=useRef()
  const locked=!!task || busy
  useEffect(()=>()=>pending.current?.abort(),[])
  useEffect(()=>()=>current?.image.close(),[current])
  useEffect(()=>()=>closeStudy(study?.token),[study])
  if (!sources.length) return pictures.length?<p className="series-warn">未找到超声或放射科检查，暂不能关联原图。请核对资料类型。</p>:null

  async function work(label,fn) {
    if (locked) return
    const job=pending.current=new AbortController()
    wait(label)
    warn('')
    try {await fn(job.signal)}
    catch (e) {if (!job.signal.aborted) warn(e.message || '无法读取此文件。')}
    finally {if (pending.current===job) wait('')}
  }
  async function accept(attachment,signal) {
    try {
      const id=await fingerprint(attachment.image)
      signal.throwIfAborted()
      if (records.some(r=>r.link.fingerprint===id)) throw new Error('同一画面已关联，如需修改请先移除原关联。')
      setCurrent({...attachment,fingerprint:id})
    } catch (e) {
      attachment.image.close()
      throw e
    } finally {pick(null)}
  }
  function load(file) {
    if (file) work('正在读取原图',async signal=>accept(await loadReviewImage(file),signal))
  }
  function series(files) {
    if (files.length) work('读取本机序列',async signal=>{
      const result=await uploadStudy(files,signal)
      if (signal.aborted) closeStudy(result.token)
      else pick(result)
    })
  }
  function save(observation) {
    work('核对关联',async signal=>{
      const {id,url}=await preview(current,observation.points)
      const link={...observation,preview_id:id}
      const links=[...records.map(r=>r.link),link]
      const {notes}=await request('/reports/series/images',{...payload,links},'POST',signal)
      signal.throwIfAborted()
      change([...records,{link,note:notes.at(-1),preview:url}])
      setCurrent(null)
    })
  }
  return <section className="image-review" aria-label="原图与报告复核">
    <div className="series-actions">
      <h3>原图与报告复核{!!records.length && ' · 已关联 '+records.length+' 张'}</h3>
      <button className="link" aria-expanded={open} onClick={()=>toggle(!open)} disabled={!!task}>
        {open?'收起复核':<><ImagePlus/>{records.length?'查看或添加原图':'添加原图'}</>}</button>
    </div>
    <div hidden={!open}>
      <p className="small">逐张核对同一次检查的脱敏影像，最多 6 张。仅确认的记录进入摘要，复测不改变医院读数和趋势。</p>
      {records.map((r,i)=><article className="review-linked" key={r.link.fingerprint}>
        <img src={r.preview} alt={'已关联 '+r.link.source+' 的缩略图'}/>
        <div><div>{r.note}</div>
          <div className="series-actions">
            <button className="link" onClick={()=>inspect(r.link.source)}>定位 {r.link.source} 原文</button>
            <button className="quiet" disabled={locked} onClick={()=>{change(records.filter((_,n)=>n!==i));warn('')}}>移除关联</button>
          </div>
        </div>
      </article>)}
      {!current && records.length<6 && <>
        {!!pictures.length && <div className="review-buttons">随报告带入
          {pictures.map((file,i)=><button key={i} className="link" disabled={locked} onClick={()=>load(file)}>查看图 {i+1} · {file.name}</button>)}
        </div>}
        <div className="review-buttons">
          <input hidden type="file" accept=".jpg,.jpeg,.png,.webp" aria-label="选择复核原图" ref={photo}
            onChange={e=>{load(e.target.files[0]);e.target.value=''}}/>
          <input hidden type="file" multiple accept=".dcm,.dicom,.nii,.nii.gz" ref={volume} aria-label="选择复核序列"
            onChange={e=>{series([...e.target.files]);e.target.value=''}}/>
          <button className="secondary" disabled={locked} onClick={()=>photo.current.click()}><ImagePlus/>选择图片</button>
          <button className="secondary" disabled={locked} onClick={()=>volume.current.click()}>DICOM / NIfTI</button>
          <small>PNG、JPG 或 WebP 单图 ≤ 16 MiB</small>
        </div>
      </>}
      {study && <Study value={study} close={()=>pick(null)}
        apply={a=>work('加载切片',signal=>accept(a,signal))}/>}
      {current && <FrameReview {...{current,sources,inspect,save,locked}} cancel={()=>{setCurrent(null);warn('')}}/>}
      {task && <Busy text={task}/>}
      <Notice text={error}/>
    </div>
  </section>
}
