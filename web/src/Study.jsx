import {useEffect,useState} from 'react'
import {Modal,Notice} from './shared'
import {request} from './client'
import {defaults,frames,seriesInfo,quality} from './studies'
import './study.css'
import {planeScale} from './geometry.js'

export function FrameGrid({images,select}) {
  return <div className={images.length===1?'volume-view':'volume-view grid-slices'}>
    {images.map(({index,src})=>{
      const img = <img src={src} alt={'第 '+(index+1)+' 层'} />
      return select && images.length>1 ?
        <button type="button" key={index} onClick={()=>select(index)}>{img}<span>{index+1}</span></button> :
        <div key={index}>{img}{images.length>1 && <span>{index+1}</span>}</div>
    })}
  </div>
}

export function Study({value,close,apply}) {
  const [study,set]=useState(value)
  const [multi,toggle]=useState(false)
  const [images,show]=useState([])
  const [error,fail]=useState('')
  const [waiting,wait]=useState(false)
  const {series,id,index,width,center}=study
  const row=series[id]
  function change(fields) {
    show([])
    set({...study,...fields})
  }
  useEffect(()=>{
    const controller=new AbortController()
    fail('')
    if (!(Number(width)>0) || center==='') {fail('请输入正数窗宽和有效窗位。');return}
    const timer=setTimeout(()=>frames(study,multi?'montage':'slice',controller.signal)
      .then(data=>{if (!controller.signal.aborted) show(data)})
      .catch(err=>{if (!controller.signal.aborted) fail(err.message)}),130)
    return ()=>{clearTimeout(timer);controller.abort()}
  },[study,multi])
  async function accept() {
    wait(true)
    try {
      const raw = Uint8Array.from(atob(images[0].src.split(',')[1]), c=>c.charCodeAt(0))
      const image=await createImageBitmap(new Blob([raw],{type:'image/png'}))
      apply({image,study,...planeScale(row,image,index),kind:'study',region:{x:0,y:0,w:image.width,h:image.height},
        file:{name:row.modality+' · 序列 '+(id+1)+' · 第 '+(index+1)+' 层'}})
    } catch {fail('预览解码失败，请重试。');wait(false)}
  }
  return <Modal title="医学影像预览" close={()=>{if(!waiting) close()}}>
    <div className="study-picker">
      <select aria-label="影像序列" value={id} onChange={e=>change(defaults(series,Number(e.target.value)))}>
        {series.map((s,i)=><option key={i} value={i}>序列 {i+1} · {seriesInfo(s)}{i===0?'（默认）':''}</option>)}
      </select>
      <div className="row">
        <span className="small">{row.order} · 第 {index+1} / {row.count} 层</span>
        {row.count>1 && <button className="link" onClick={()=>{show([]);toggle(!multi)}}>{multi?'返回单层':'多层对照'}</button>}
      </div>
      <Notice text={error}/>
      {!!images.length ? <FrameGrid images={images} select={i=>{change({index:i});toggle(false)}}/> :
        !error && <div className="volume-view">正在生成预览…</div>}
      {row.count>1 && !multi && <input aria-label="切片层号" type="range" min="1" max={row.count} value={index+1}
        onChange={e=>change({index:Number(e.target.value)-1})}/>}
      <div className="windowing">
        <label>窗宽<input type="number" step="any" value={width} onChange={e=>change({width:e.target.value})}/></label>
        <label>窗位<input type="number" step="any" value={center} onChange={e=>change({center:e.target.value})}/></label>
        <button className="link" onClick={()=>change({center:row.center,width:row.width_window})}>恢复</button>
      </div>
      <div className="small" style={{whiteSpace:'pre-line'}}>{quality(row)}</div>
      <small>{row.calibration ? row.calibration+' · 可框选测量本层，使用前请核对间距和切面。':'平面标定未通过核对，框选仅输出预览图像素。'}</small>
      <span className="small">仅供预览，按原始像素比例显示。序列在本机保留最多 10 分钟，请核对图内是否有个人信息。</span>
      <button className="primary" disabled={waiting||!images.length||multi} onClick={accept}>
        {multi?'点选一张切片继续':'使用第 '+(index+1)+' 层'}</button>
    </div>
  </Modal>
}

export function ToolStatus() {
  const [data,set]=useState()
  const [error,fail]=useState('')
  function refresh() {
    set(null);fail('')
    request('/assistant/tools',null,'GET').then(set).catch(err=>fail(err.message))
  }
  return <details className="tool-health" onToggle={e=>{if(e.target.open && !data) refresh()}}>
    <summary>本机工具状态</summary>
    <Notice text={error}/>
    {data ? data.tools.map(t=><div className="row" key={t.id}>
      <span>{t.role} · {t.label}</span><b className={t.ready?'':'pending-tool'}>{t.note || (t.ready?'可用':'缺少依赖或服务')}</b>
    </div>) : !error && <p>正在检查本机服务…</p>}
    <p className="small">检查本机依赖、索引和服务，不验证云端账户。可用表示通过基础检查，具体能力取决于资料类型。</p>
    <button className="link" onClick={refresh}>重新检查</button>
  </details>
}
