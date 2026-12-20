import { useEffect, useRef, useState } from 'react'
import { grayscale } from './imageFeatures'
import { Download, ScanLine } from 'lucide-react'
import { dimensions } from './geometry'

export function useGeometry({pixels, width, height, region, anchor}, canvas) {
  const [last, setLast] = useState(null)
  const gray = useRef(null)
  useEffect(() => {
    if (!pixels) {
      setLast(null)
      return
    }
    // A new mask invalidates even a partially computed result. Debounce slider input.
    let worker
    const finish = result => setLast({pixels, anchor, result})
    const timer = setTimeout(() => {
      const fail = () => {worker?.terminate(); finish({issue:'failed'})}
      try {
        worker = new Worker(new URL('./geometry.worker.js', import.meta.url), {type:'module'})
        worker.onmessage = ev => {worker.terminate(); finish(ev.data)}
        worker.onerror = fail
        // Desk remounts for every new image. The base canvas never contains annotations.
        if (!gray.current) {
          const ctx = canvas.current.getContext('2d')
          gray.current = grayscale(ctx.getImageData(0, 0, width, height).data)
        }
        worker.postMessage({pixels, width, height, region, anchor, gray:gray.current})
      } catch {fail()}
    }, 90)
    return () => {clearTimeout(timer); worker?.terminate()}
  }, [pixels, width, height, region, anchor, canvas])
  return pixels && last?.pixels === pixels && last.anchor === anchor ? last.result : null
}

const issues = {
  failed: '测量失败，请重新载入图片后再试。',
  empty: '当前没有前景，无法测量。',
  full: '整个选区都是前景，请检查选框或阈值。',
  missing: '选中的位置已不在前景中，请重新点选或切换到最大区域。',
}

function format(n, digits = 1) {
  if (n == null) return '—'
  if (n > 0 && (n < 10 ** -digits || n > 1e9)) return n.toExponential(2)
  return n.toLocaleString('zh-CN', {minimumFractionDigits: digits, maximumFractionDigits: digits})
}

export function GeometryLines({result, image}) {
  if (!result?.area) return null
  const pos = p => ({x:p.x / image.width * 100 + '%', y:p.y / image.height * 100 + '%'})
  const {left, top, right, bottom} = result.bounds
  return <>
  {result.components > 1 && <rect x={left / image.width * 100 + '%'} y={top / image.height * 100 + '%'}
    width={(right-left) / image.width * 100 + '%'} height={(bottom-top) / image.height * 100 + '%'}
    fill="none" stroke="white" strokeDasharray="3 4" strokeWidth="1.5" />}
  {result.lines?.map(({a, b}, i) => {
    const start = pos(a), end = pos(b)
    const color = i ? '#ffa9d4' : '#ffe07b'
    return <g className="us-axis" key={i}>
      <line x1={start.x} y1={start.y} x2={end.x} y2={end.y} stroke="#122431" strokeWidth="4" />
      <line x1={start.x} y1={start.y} x2={end.x} y2={end.y} stroke={color} strokeWidth="2"
        strokeDasharray={i ? '6 4' : undefined} />
      {[start, end].map((p, j) => <circle key={j} cx={p.x} cy={p.y} r="4" fill={color} stroke="#122431" />)}
    </g>
  })}
  </>
}

export function GeometryPanel({editor:e, result:r, scale, reference, hidden, toggle}) {
  const px = dimensions(r)
  const mm = dimensions(r, scale)
  const picking = e.tool === 'pick'
  function download() {
    const {features, ...geometry} = r
    const data = {
      image_px: {width:e.width, height:e.height}, roi_px:e.region,
      source:e.result.scores ? 'model' : 'import', threshold:e.result.scores ? e.threshold / 100 : null,
      padded:e.result.scores ? e.padded : null, edits:e.strokes.length,
      selection:e.anchor || 'largest', connectivity:4,
      method:'centroid chords on principal axes, exposed pixel edges including holes',
      geometry_px:geometry, calibration:mm ? {points_px:reference, mm_per_pixel:scale} : null,
      image_features:features,
      feature_method:{
        version:1, gray_range:[0,255], histogram_bin_width:8,
        height_width_ratio:'image-aligned bounding box height / width',
        solidity:'foreground area / convex hull of pixel cells',
        edge:'mean absolute intensity difference across the boundary, 5 px apart',
        bright:'8-connected interior groups at or above max(180, ceil(mean + 2.5 * sd)), research only',
      },
      dimensions_mm:mm,
    }
    const link = document.createElement('a')
    const url = URL.createObjectURL(new Blob([JSON.stringify(data, null, 2)], {type:'application/json'}))
    link.href = url
    link.download = 'region-measurements.json'
    link.click()
    setTimeout(() => URL.revokeObjectURL(url), 1000)
  }
  const metrics = [
    ['长径', 'long', 'px','mm'], ['短径','short','px','mm'],
    ['面积','area','px²','mm²'], ['周长','perimeter','px','mm'],
    ['长短径比','ratio'], ['圆形度','circularity'],
  ]
  return <section className="us-geometry" aria-label="自动几何测量">
    <div className="us-geometry-title">
      <h2><ScanLine />自动测量</h2>
      <span className="small">{e.anchor ? '点选区域' : '最大区域'}{r?.components ? ' · 共 ' + r.components + ' 块' : ''}</span>
      {r?.area && <button className="link" onClick={download}><Download />导出数据</button>}
    </div>
    {!r || r.issue ? <p role="status">{r ? issues[r.issue] : '正在测量…'}</p> : <>
      <dl className="us-metrics">
        {metrics.map(([name, key, unit, scaled]) => <div key={key}>
          <dt>{name}</dt>
          <dd>{unit ? format(px[key], key === 'area' || key === 'perimeter' ? 0 : 1) : format(r[key], 3)}
            {px[key] != null && <span>{unit}</span>}</dd>
          {mm && mm[key] != null && <dd className="us-physical">≈ {format(mm[key], 2)} {scaled}</dd>}
        </div>)}
      </dl>
      {r.touchesEdge && <p className="us-tip">该区域接触图像或选框边缘，可能被截断。请扩大选框后核对。</p>}
      {!r.lines && <p className="us-tip">区域太小或中心不在前景内，无法给出可靠的中心径线。</p>}
    </>}
    <div className="us-geometry-actions">
      {(r?.lines || r?.components > 1 && r?.area) && <button className="link" disabled={!e.visible} onClick={toggle}>{hidden ? '显示径线' : '隐藏径线'}</button>}
      {((r?.components > 1) || e.anchor || picking) && <>
        <button className="link" onClick={() => e.select('pick')}>{picking ? '取消点选' : '点选区域'}</button>
        {e.anchor && <button className="link" onClick={() => e.pick(null)}>改测最大区域</button>}
      </>}
    </div>
    {picking && <p className="us-tip">请在图中点击要测量的青色区域。</p>}
    {r?.components > 1 && r.area && e.visible && !hidden && <p className="small">白色虚线框标出当前测量的区域。下载掩膜会保留全部区域。</p>}
    {r?.area && <p className="small">{mm ? '按参考线等比例换算。' : '未标定，仅显示原图像素。'}
      长短径从重心沿主轴测到两侧边界。周长按像素边统计，含孔洞。仅供研究。</p>}
  </section>
}
