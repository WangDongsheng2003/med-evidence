import {useEffect, useRef, useState} from 'react'
import {drawPreview} from './vision'
import {Modal} from './shared'
import {imagePoint, distance, mmPerPixel} from './calipers'
import {selection} from './maskEdit'

export function Preview({attachment}) {
  const canvas = useRef()
  useEffect(() => {drawPreview(canvas.current,attachment.image,attachment.region)},[attachment])
  return <canvas ref={canvas} aria-label="图片预览" />
}

export function Calibrate({attachment,close,apply}) {
  const {image}=attachment
  const {width,height}=image
  const [points,setPoints]=useState([])
  const [mm,setLength]=useState('')
  const [checked,check]=useState(false)
  const ratio=points.length===2 && distance(points)>=10 && mmPerPixel(points,mm)
  return <Modal title="按图中标尺校准" close={close}>
    <p>依次点击同一标尺的两个刻度，间隔至少 10 像素。再次点击可重选。缺少可靠标尺请保留像素。</p>
    <div className="assistant-crop">
      <Preview attachment={{image,region:{x:0,y:0,w:width,h:height}}}/>
      <svg viewBox={'0 0 '+width+' '+height} preserveAspectRatio="none" aria-label="选择标尺两端"
        onClick={e=>{
          const p=imagePoint(e.clientX,e.clientY,e.currentTarget.getBoundingClientRect(),width,height)
          setPoints(points.length===1?[points[0],p]:[p])
          check(false)
        }}>
        {points.length===2 && <line x1={points[0].x} y1={points[0].y} x2={points[1].x} y2={points[1].y}
          stroke="#ffe478" strokeWidth="2" vectorEffect="non-scaling-stroke"/>}
        {points.map((p,i)=><circle key={i} cx={p.x} cy={p.y} r={width/120} fill="#ffe478"/>)}
      </svg>
    </div>
    <label>实际间距（mm）<input type="number" min="0" step="any" value={mm} onChange={e=>{setLength(e.target.value);check(false)}}/></label>
    <p>{ratio ? distance(points).toFixed(1)+' 像素，每像素 '+Number(ratio.toPrecision(6))+' mm' : '请选择两个有效刻度并填写正数。'}</p>
    <label><input type="checkbox" checked={checked} onChange={e=>check(e.target.checked)}/>已确认单位、横纵比例一致，标尺适用于目标区域</label>
    <div className="assistant-actions">
      <button className="quiet" onClick={()=>apply({})}>仅用像素</button>
      <button className="primary" disabled={!ratio || !checked} onClick={()=>apply({scale:[ratio,ratio],ruler:{marks:points,mm:Number(mm)},
        calibration:'手动标尺 · 参考长度 '+Number(mm)+' mm，行列间距均为 '+Number(ratio.toPrecision(6))+' mm，需复核。'})}>使用标定</button>
    </div>
  </Modal>
}

export function Crop({attachment,close,apply}) {
  const {image,roi} = attachment
  const {width,height} = image
  const start = useRef()
  const [box,setBox] = useState(roi)
  const point = e => imagePoint(e.clientX,e.clientY,e.currentTarget.getBoundingClientRect(),width,height)
  function finish(e) {
    if (e.pointerId !== start.current?.id) return
    setBox(selection(start.current.p,point(e)))
    start.current = null
  }
  return <Modal title="框选目标" close={close}>
    <p className="small">在原图上拖动，框住目标并留出少量边缘。更改选区后需重新执行。</p>
    <div className="assistant-crop">
      <Preview attachment={{image,region:{x:0,y:0,w:width,h:height}}} />
      <svg viewBox={'0 0 ' + width + ' ' + height} preserveAspectRatio="none" aria-label="拖动框选目标"
        onPointerDown={e => {
          if (!e.isPrimary || e.button !== 0) return
          e.currentTarget.setPointerCapture(e.pointerId)
          start.current = {id:e.pointerId,p:point(e)}
        }}
        onPointerMove={e => {
          if (start.current?.id === e.pointerId) setBox(selection(start.current.p,point(e)))
        }} onPointerUp={finish} onPointerCancel={() => {start.current=null; setBox(roi)}}>
        {box && <rect x={box.x} y={box.y} width={box.w} height={box.h}
          fill="#23b5ab22" stroke="#ffe478" strokeWidth="2" vectorEffect="non-scaling-stroke" />}
      </svg>
    </div>
    <div className="assistant-actions">
      <button className="quiet" onClick={() => apply(null)}>恢复全图</button>
      <button className="primary" disabled={!box || box.w < 8 || box.h < 8}
        onClick={() => apply(box)}>使用选区</button>
    </div>
  </Modal>
}
