import {useEffect,useRef,useState} from 'react'
import {Modal,Notice} from './shared'
import {Calibrate,Crop} from './ImageSelection'
import {imagePoint,distance} from './calipers'
import {dimensions} from './geometry'
import {drawPreview} from './vision'
import {compatibility,contours,frameOf,possibleMatches} from './imageReview.js'
import {departments} from './mdt'

function Viewer({current,mask,points,place,selected,overlay,disabled,zoom=0}) {
  const canvas=useRef()
  const {image,region}=current
  const {width,height}=image
  const radius=zoom?8/zoom:Math.max(width,height)/55
  useEffect(()=>{
    if (zoom) {
      const c=canvas.current
      c.width=width
      c.height=height
      c.getContext('2d').drawImage(image,0,0)
    } else drawPreview(canvas.current,image,region,overlay?mask?.pixels:null)
  },[image,region,mask,overlay,zoom,width,height])
  return <div className="review-frame">
    <canvas ref={canvas} aria-label="复核影像" style={zoom?{width:width*zoom}:undefined}/>
    <svg aria-label={zoom?'放大选择两点':'在图中选择两点'} viewBox={'0 0 '+width+' '+height} preserveAspectRatio="none"
      onClick={e=>{
        if (!disabled) place(imagePoint(e.clientX,e.clientY,e.currentTarget.getBoundingClientRect(),width,height))
      }}>
      {overlay && mask?.regions.map(({center:{x,y}},i)=><g key={i}>
        <circle cx={x} cy={y} r={radius} fill={i===selected?'#047e76':'#112e48'} stroke="#fff" vectorEffect="non-scaling-stroke"/>
        <text x={x} y={y} textAnchor="middle" dominantBaseline="central" fill="white" fontSize={radius*1.55}>{i+1}</text>
      </g>)}
      {points.length===2 && <line x1={points[0].x} x2={points[1].x} y1={points[0].y} y2={points[1].y}
        stroke="#ffdc50" strokeWidth="2" vectorEffect="non-scaling-stroke"/>}
      {points.map(({x,y},i)=><circle key={i} cx={x} cy={y} r={radius/2} fill="#ffdc50"/>)}
    </svg>
  </div>
}

const nameOf=({item,row,key,excerpt})=>key+' · '+(item.date || '日期待核')+' '+departments[item.role]+
  (excerpt?' · 第 '+excerpt.line+' 行摘录':
    row?' '+row.site+row.level+' '+(row.target || '第 '+row.line+' 行'):' · 整份检查')

function Detail({current,points,apply,close}) {
  const [draft,mark]=useState(points)
  const [zoom,setZoom]=useState(1)
  return <Modal title="放大复测" close={close}>
    <p className="small">滚动查看当前画面，点击两端测距。按源画面坐标计算，放大不改变标定。</p>
    <div className="review-zoom">
      <Viewer current={current} zoom={zoom} points={draft}
        place={p=>mark(draft.length===1?[draft[0],p]:[p])}/>
    </div>
    <div className="review-buttons">
      <button className="secondary" onClick={()=>setZoom(zoom===1?2:1)}>{zoom===1?'放大到 200%':'恢复 100%'}</button>
      <span>{draft.length===2?distance(draft).toFixed(2)+' px':'选取两个端点'}</span>
      <button className="primary" disabled={draft.length!==2 || distance(draft)<1}
        onClick={()=>{apply(draft);close()}}>使用测距</button>
    </div>
  </Modal>
}

export default function FrameReview({current,sources,save,inspect,cancel,locked}) {
  const [fields,set]=useState({source:'',day:'',plane:'',side:''})
  const [points,mark]=useState([])
  const [manual,calibrate]=useState({})
  const [axis,choose]=useState('')
  const [aligned,align]=useState(false)
  const [confirmed,confirm]=useState(false)
  const [mask,show]=useState(null)
  const [selected,select]=useState(0)
  const [overlay,toggle]=useState(true)
  const [modal,open]=useState('')
  const [processing,wait]=useState(false)
  const [error,warn]=useState('')
  const pending=useRef()
  useEffect(()=>()=>pending.current?.abort(),[])
  const {image:{width,height},study,fingerprint}=current
  const scale=current.scale || manual.scale
  const source=sources.find(s=>s.key===fields.source)
  const {item,row}=source || {}
  const link={...fields,fingerprint,width,height,frame:frameOf(current),ruler:manual.ruler,
    points:points.length===2?points:null}
  const {reasons,conflict}=compatibility(source,link,scale)
  const matches=possibleMatches(sources,link)
  const busy=locked || processing
  const complete=points.length===2 && distance(points)>=1
  const candidate=mask?.regions[selected]
  const stats=candidate && dimensions(candidate,scale)
  const length=complete && scale && Math.hypot((points[1].x-points[0].x)*scale[1],(points[1].y-points[0].y)*scale[0])
  function invalidate() {
    confirm(false)
    align(false)
    choose('')
  }
  function edit(change) {
    set({...fields,...change})
    invalidate()
  }
  function measure(next) {
    mark(next)
    invalidate()
  }
  async function segment(roi) {
    open('')
    if (!roi && !window.confirm('请确认这是单幅甲状腺超声图，候选轮廓仅辅助定位。')) return
    const job=pending.current=new AbortController()
    show(null)
    warn('')
    wait(true)
    try {
      const result=await contours({...current,scale},roi,job.signal)
      if (!job.signal.aborted) {show(result);select(0);toggle(true)}
    } catch (e) {
      if (!job.signal.aborted) warn(e.message)
    } finally {wait(false)}
  }
  return <div className="review-pair">
    <div>
      <div className="series-actions"><b>{current.file.name}</b>
        <button className="link" disabled={locked} onClick={cancel}>移除原图</button></div>
      <Viewer {...{current,mask,points,overlay,selected}} disabled={busy}
        place={p=>measure(points.length===1?[points[0],p]:[p])}/>
      <p className="small">{width} × {height} px · {current.calibration || manual.calibration || '未标定，仅显示像素。'} 点击两端手动测距。</p>
      {!!points.length && <div className="series-actions">
        <strong>{complete?distance(points).toFixed(2)+' px'+(length?' · '+length.toFixed(2)+' mm':''):
          points.length===1?'再选一个端点':'间距太小，请重选'}</strong>
        <button className="link" disabled={busy} onClick={()=>measure([])}>清除测距</button>
      </div>}
      <div className="review-buttons">
        <button className="secondary" disabled={busy} onClick={()=>open('zoom')}>放大复测</button>
        {!study && <button className="secondary" disabled={busy} onClick={()=>open('ruler')}>{scale?'重新标定':'标尺校准'}</button>}
        <button className="secondary" disabled={busy} onClick={()=>open('box')}>框选分割</button>
        {(!study || link.frame.modality==='US') && <button className="link" disabled={busy} onClick={()=>segment(null)}>甲状腺超声分割</button>}
      </div>
      {processing && <p role="status">正在本机分割… <button className="link" onClick={()=>pending.current.abort()}>取消分割</button></p>}
      <Notice text={error}/>
      {mask && <div className="review-mask">
        <div className="series-actions"><b>{mask.method}</b>
          <button className="link" onClick={()=>toggle(!overlay)}>{overlay?'隐藏轮廓':'显示轮廓'}</button></div>
        <select aria-label="查看候选区域" value={selected} onChange={e=>select(Number(e.target.value))}>
          {mask.regions.map((_,i)=><option key={i} value={i}>候选区域 {i+1}</option>)}
        </select>
        <p>截面积 {stats.area.toFixed(2)} {scale?'mm²':'px²'}
          {stats.long && ' · 中心弦长 '+stats.long.toFixed(2)+' × '+stats.short.toFixed(2)+(scale?' mm':' px')}</p>
        {candidate.touchesEdge && <p className="series-warn">候选区域触及图像边界，请核对是否完整。</p>}
        <small>青线为模型候选，最多标记 5 块。仅供定位，不写入报告、不参与复测差值。</small>
      </div>}
    </div>
    <div className="review-check">
      <b>对应哪次检查？</b>
      <select aria-label="对应的报告或目标" value={fields.source} disabled={busy} onChange={e=>edit({source:e.target.value})}>
        <option value="">暂不关联，仅查看原图</option>
        {sources.map(s=><option value={s.key} key={s.key}>{nameOf(s)}</option>)}
      </select>
      {item && <div className="review-quote">
        <button className="link" onClick={()=>inspect(fields.source)}>{item.kind} {item.date || '日期待核'} · 查看 {fields.source} 原文</button>
        <p>{row?.quote || source.excerpt?.quote || '仅关联整份检查，请先查看原文。'}</p>
        {row?.warnings.map(w=><small key={w}>{w}　</small>)}
      </div>}
      <p className="small">按图上标注或检查记录独立填写。无依据请留空，勿用报告尺寸反推标尺。</p>
      <div className="review-fields">
        <label>影像检查日期<input type="date" value={fields.day} disabled={busy} onChange={e=>edit({day:e.target.value})}/></label>
        <label>侧别<select aria-label="侧别" value={fields.side} disabled={busy} onChange={e=>edit({side:e.target.value})}>
          <option value="">未知</option><option>左</option><option>右</option><option>峡部</option>
        </select></label>
        <label>切面<select aria-label="切面" value={fields.plane} disabled={busy} onChange={e=>edit({plane:e.target.value})}>
          <option value="">未知</option>
          {['横切','纵切','轴位','冠状位','矢状位','其他'].map(v=><option key={v}>{v}</option>)}
        </select></label>
      </div>
      {!!matches.length && <div className="review-buttons">{fields.side?'同日同侧':'同日'}候选
        {matches.map(s=><button className="link" key={s.key} onClick={()=>edit({source:s.key})}>{s.key}</button>)}
      </div>}
      {conflict?<p className="series-warn" role="alert">{conflict}请重新核对，暂不关联。</p>:
        reasons.length?<p className="small">{reasons.join('、')}，不计算差值。</p>:
          <>
            <select aria-label="报告对应读数" value={axis} disabled={busy} onChange={e=>{choose(e.target.value);align(false);confirm(false)}}>
              <option value="">只并排查看，不计算差值</option>
              {row.dimensions_mm.map((v,i)=><option key={i} value={i+1}>第 {i+1} 个读数 · {v} mm</option>)}
            </select>
            {axis && <label><input type="checkbox" disabled={busy} checked={aligned} onChange={e=>{align(e.target.checked);confirm(false)}}/>
              已确认同一切面、同一测量方向及标定有效</label>}
            {aligned && <p>复测减报告　{(length-row.dimensions_mm[Number(axis)-1]).toFixed(2)} mm</p>}
          </>}
      <label><input type="checkbox" checked={confirmed} disabled={busy || !item || !!conflict || (!!axis && !aligned)}
        onChange={e=>confirm(e.target.checked)}/>已核对同一人、同次检查{row?'且为同一目标':source?.excerpt?'及对应原文':'，仅关联检查'}</label>
      <button className="primary" disabled={busy || !confirmed || !!conflict || (!!axis && !aligned) || (!!points.length && !complete)}
        onClick={()=>save({...link,confirmed,axis:axis?Number(axis):null,aligned})}>确认关联</button>
    </div>
    {modal==='zoom' && <Detail {...{current,points}} apply={measure} close={()=>open('')}/>}
    {modal==='ruler' && <Calibrate attachment={current} close={()=>open('')} apply={result=>{
      open('');calibrate(result);show(null);measure([]);warn('')
    }}/>}
    {modal==='box' && <Crop attachment={current} close={()=>open('')} apply={roi=>roi?segment(roi):open('')}/>}
  </div>
}
