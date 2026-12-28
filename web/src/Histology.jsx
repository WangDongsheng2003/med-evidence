import {useEffect,useRef,useState} from 'react'
import {request} from './client'
import {loadAttachment} from './assistantTools'
import {fields} from './histology'

export function SlidePicker({choice,select}) {
  const [file,choose]=useState(null)
  const [error,warn]=useState('')
  const active=useRef()
  useEffect(()=>()=>active.current?.abort(),[])
  function reset(next) {
    active.current?.abort()
    choose(next)
    warn('')
    select(next?{pending:true}:null)
  }
  async function sample() {
    if (!file.size || file.size>2*1024**3) return warn('请选择非空且不超过 2 GiB 的单文件切片。')
    const controller=active.current=new AbortController()
    select({busy:true})
    warn('')
    try {
      const response=await fetch('/assistant/slide-fields',{method:'POST',mode:'same-origin',redirect:'error',
        headers:{'X-Med-Evidence':'local'},body:file.slice(0,file.size,'application/octet-stream'),signal:controller.signal})
      const data=await response.json()
      if (!response.ok) throw new Error(typeof data.detail==='string'?data.detail:'请核对切片格式。')
      if (!controller.signal.aborted) select({...data,anchor:0,confirmed:false})
    } catch(err) {
      if (controller.signal.aborted) return
      select({pending:true})
      warn(err.message)
    }
  }
  return <details className="case-supplement">
    <summary>大切片分区取样（可选）{choice?.tiles && ' · '+choice.tiles.length+' 个视野'}</summary>
    <small>单文件 SVS、NDPI 或分块 TIFF，最多 2 GiB。仅在本机抽取局部视野。</small>
    {!file?<input type="file" aria-label="病理大切片" accept=".svs,.tif,.tiff,.ndpi" onChange={e=>reset(e.target.files[0])}/>:
      <button type="button" className="link" onClick={()=>reset(null)}>移除切片 ×</button>}
    {choice?.pending && <button type="button" className="link" onClick={sample}>已脱敏，读取切片</button>}
    {choice?.busy && <small role="status">正在读取，可移除切片以取消。</small>}
    {error && <small className="assistant-error" role="alert">{error}</small>}
    {choice?.tiles && <>
      <small>{choice.width} × {choice.height} px · 选择参考视野，下方为原图左上角坐标</small>
      <div className="slide-grid">
        {choice.tiles.map(({x,y,thumb},i)=><button type="button" key={i} aria-pressed={choice.anchor===i}
          onClick={()=>select({...choice,anchor:i})}>
          <img src={'data:image/png;base64,'+thumb} alt={'参考视野 '+(i+1)}/>{x}, {y}
        </button>)}
      </div>
      <label className="case-confirm"><input type="checkbox" checked={choice.confirmed}
        onChange={e=>select({...choice,confirmed:e.target.checked})}/>确认是 H&amp;E 切片，检索已取样视野</label>
    </>}
  </details>
}

function BlockPreview({rgb}) {
  const view=useRef()
  useEffect(()=>{
    const data=atob(rgb)
    const ctx=view.current.getContext('2d')
    const pixels=ctx.createImageData(224,224)
    for (let i=0,j=0;i<data.length;i+=3,j+=4) {
      pixels.data[j]=data.charCodeAt(i)
      pixels.data[j+1]=data.charCodeAt(i+1)
      pixels.data[j+2]=data.charCodeAt(i+2)
      pixels.data[j+3]=255
    }
    ctx.putImageData(pixels,0,0)
  },[rgb])
  return <canvas width={224} height={224} ref={view}/>
}

export function BlockPicker({choice,select}) {
  return <section className="block-picker">
    <b>病理科 · {choice.tiles.length} 个独立视野</b>
    <small>按文件名排序，每块仅取首帧中心 224 × 224 px。{choice.qualityOnly?'仅检查亮度与近黑、近白占比。':'相似视野检索需指定参考图块。'}</small>
    <div>{choice.tiles.map((t,i)=><button key={i} type="button" disabled={choice.qualityOnly} aria-pressed={!choice.qualityOnly && choice.anchor===i}
      aria-label={'参考图块 '+(i+1)} onClick={()=>select({...choice,anchor:i})}>
      <BlockPreview rgb={t.rgb}/>{!choice.qualityOnly && choice.anchor===i?'参考 ':''}{i+1}
    </button>)}</div>
    <label><input type="checkbox" checked={!!choice.qualityOnly}
      onChange={e=>select({...choice,confirmed:false,qualityOnly:e.target.checked})}/>同一病例，染色未确认，仅检查图块质量</label>
    <label><input type="checkbox" checked={choice.confirmed}
      onChange={e=>select({...choice,qualityOnly:false,confirmed:e.target.checked})}/>确认是同一病例的 H&amp;E 图块，检索相似视野</label>
  </section>
}

export function FieldPicker({file,choice,select,verified=false}) {
  const [size,setSize]=useState(null)
  const [status,setStatus]=useState('检查病理模型…')
  const [error,setError]=useState('')
  const canvas=useRef()
  useEffect(()=>{
    const controller=new AbortController()
    const {signal}=controller
    setSize(null)
    setError('')
    loadAttachment(file).then(photo=>{
      if (!photo.image) throw new Error('请选择 PNG 或 JPG 原图。')
      try {
        if (signal.aborted) return
        const {width,height}=photo.image
        const view=canvas.current
        const scale=Math.min(1,640/Math.max(width,height))
        view.width=Math.max(1,Math.round(width*scale))
        view.height=Math.max(1,Math.round(height*scale))
        view.getContext('2d').drawImage(photo.image,0,0,view.width,view.height)
        setSize({width,height})
      } finally {photo.image.close()}
    }).catch(()=>{if (!signal.aborted) setError('图片无法读取，请核对 PNG 或 JPG 原图。')})
    setStatus(verified?'':'检查病理模型…')
    if (!verified) request('/assistant/tools',null,'GET',signal).then(({tools})=>{
      const item=tools.find(t=>t.id==='histology')
      if (!signal.aborted) setStatus(item?.ready?'':item?.note || '未配置病理模型。')
    }).catch(()=>{if (!signal.aborted) setStatus('无法检查模型状态。')})
    return ()=>controller.abort()
  },[file,verified])
  const boxes=size?fields(size.width,size.height):[]
  const enough=boxes.length>=2
  return <section className="he-picker">
    <label className="case-confirm">
      <input type="checkbox" disabled={!enough || !!status} checked={!!choice}
        onChange={e=>select(e.target.checked?{...size,anchor:0,confirmed:true}:null)}/>
      确认是 H&amp;E 局部图，检索相似视野
    </label>
    <small>{error || (size && !enough ? '原图需至少能放下两个 224 × 224 视野，请勿放大凑尺寸。' : status ||
      (choice?'点选参考框，按原始像素检索。':'勾选后由 Phikon-v2 提取特征，未勾选时仅查看画面。'))}</small>
    <div className="he-map" hidden={!choice}>
      <canvas ref={canvas} aria-label="病理局部图取样范围"/>
      {choice && boxes.map(({x,y},i)=><button type="button" key={i} aria-pressed={choice.anchor===i}
        aria-label={'参考视野 '+(i+1)} onClick={()=>select({...choice,anchor:i})}
        style={{left:(100*x/size.width)+'%',top:(100*y/size.height)+'%',
          width:(22400/size.width)+'%',height:(22400/size.height)+'%'}}>{i+1}</button>)}
    </div>
    {choice && <small>参考视野 {choice.anchor+1} · 共 {boxes.length} 个取样框 · 框外区域不参与</small>}
  </section>
}

export function FieldMatches({record}) {
  return <details open className="he-matches">
    <summary>[{record.ref}] 病理相似视野　<small>{record.model} · {record.seconds} 秒</small></summary>
    {!record.images && <ul>{record.items.map((item,i)=><li key={i}>{item}</li>)}</ul>}
    <div>{record.images?.map((image,i)=><figure key={i}>
      <img src={'data:image/png;base64,'+image} alt={i?'相似视野 '+i:'参考视野'}/>
      <figcaption>{record.numbers && <b>视野 {record.numbers[i]} · </b>}{record.items[i]}</figcaption>
    </figure>)}</div>
    <small>每框 224 × 224 px，原图左上角为 (0, 0)。余弦相似度仅供视野对照。</small>
  </details>
}
