import { useRef, useState } from 'react'
import { imagePoint } from './calipers'
import { selection } from './maskEdit'

export default function MaskLayer({editor: e}) {
  const drag = useRef(null)
  const [preview, setPreview] = useState(null)
  const {width, height, roi, tool, busy} = e
  const boxing = tool === 'box'
  const point = ev => imagePoint(ev.clientX, ev.clientY, ev.currentTarget.getBoundingClientRect(), width, height)
  const color = tool === 'erase' ? '#ff925b' : '#35ffe2'
  const rect = boxing && preview?.points ? selection(preview.points[0], preview.cursor) : roi

  function down(ev) {
    if (busy || ev.button !== 0 || !ev.isPrimary) return
    ev.currentTarget.setPointerCapture(ev.pointerId)
    const cursor = point(ev)
    drag.current = {id:ev.pointerId, points:[cursor]}
    setPreview({cursor, points:[cursor]})
  }

  function move(ev) {
    if (busy || !ev.isPrimary) return
    const cursor = point(ev)
    if (!drag.current) {
      if (!boxing) setPreview({cursor})
      return
    }
    if (drag.current.id !== ev.pointerId) return
    if (!boxing) drag.current.points.push(cursor)
    setPreview({cursor, points:drag.current.points})
  }

  function cancel() {
    drag.current = null
    setPreview(null)
  }

  function up(ev) {
    if (drag.current?.id !== ev.pointerId) return
    const {points} = drag.current
    const cursor = point(ev)
    cancel()
    if (busy) return
    if (boxing) e.changeArea(selection(points[0], cursor))
    else e.add({points:[...points, cursor], radius:e.radius, value:tool === 'add' ? 255 : 0})
  }

  return <svg className="us-ink" viewBox={'0 0 ' + width + ' ' + height}
    preserveAspectRatio="none" aria-hidden="true" data-active={['box','add','erase'].includes(tool) && !busy}
    onPointerDown={down} onPointerMove={move} onPointerUp={up} onPointerCancel={cancel}
    onLostPointerCapture={cancel} onPointerLeave={() => {if (!drag.current) setPreview(null)}}
    onClick={ev => ev.stopPropagation()}>
    {rect && (e.visible || boxing) && <g>
      <path fill="#00111f" opacity=".35" fillRule="evenodd"
        d={'M0 0H'+width+'V'+height+'H0Z M'+rect.x+' '+rect.y+'h'+rect.w+'v'+rect.h+'h-'+rect.w+'Z'} />
      <rect x={rect.x} y={rect.y} width={rect.w} height={rect.h} fill="none" stroke="#ffdc88"
        strokeWidth="2" strokeDasharray="7 4" vectorEffect="non-scaling-stroke" />
    </g>}
    {!boxing && preview && <g opacity=".8">
      {preview.points && <polyline points={preview.points.map(p=>p.x+','+p.y).join(' ')}
        strokeWidth={2 * e.radius} stroke={color} strokeLinejoin="round" strokeLinecap="round" fill="none" />}
      <circle cx={preview.cursor.x} cy={preview.cursor.y} r={e.radius} fill={preview.points ? color : 'none'}
        stroke={color} vectorEffect="non-scaling-stroke" strokeWidth="1.5" />
    </g>}
  </svg>
}
