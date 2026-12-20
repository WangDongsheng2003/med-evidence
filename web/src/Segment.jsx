import { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { ScanLine, Download, Crop, Brush, Eraser, Undo2 } from 'lucide-react'
import { applyStrokes, drawMask, encodeMask, restore } from './maskEdit'
import { fit, thumbnail } from './thumbnail'
import { readMask } from './Viewer'

async function localRequest(path, signal, body) {
  if (!['localhost', '127.0.0.1', '[::1]'].includes(location.hostname)) {
    throw new Error('请通过本机地址打开工作台。')
  }
  const response = await fetch(path, {
    method: body ? 'POST' : 'GET', body, signal, mode: 'same-origin', redirect: 'error',
    cache: 'no-store',
    headers: body ? {'Content-Type': 'application/octet-stream', 'X-Med-Evidence': 'local'} : {},
  }).catch(() => { throw new Error('无法连接本机分割服务。') })
  if (!response.ok) {
    const data = await response.json().catch(() => null)
    throw new Error(typeof data?.detail === 'string' ? data.detail : '分割接口不可用，请检查工作台版本。')
  }
  return response
}

export function useSegment(image, tool, choose, saved = {}) {
  const {width, height} = image
  const layer = useRef()
  const active = useRef()
  const [busy, setBusy] = useState('')
  const [status, setStatus] = useState(null)
  const [result, setResult] = useState(saved.result ?? null)
  const [error, setError] = useState('')
  const [roi, setRoi] = useState(saved.roi ?? null)
  const [padded, setPadded] = useState(saved.padded ?? true)
  const [threshold, setThreshold] = useState(saved.threshold ?? 50)
  const [visible, setVisible] = useState(true)
  const [radius, setRadius] = useState(Math.max(2, Math.round(Math.min(width, height) / 60)))
  const [strokes, setStrokes] = useState(saved.strokes ?? [])
  const [count, setCount] = useState(0)
  const [anchor, setAnchor] = useState(saved.anchor ?? null)
  const region = useMemo(() => roi || {x:0, y:0, w:width, h:height}, [roi, width, height])
  const base = useMemo(() => {
    if (!result) return null
    return result.binary || restore(result.scores, result.box, region, width, height, threshold / 100)
  }, [width, height, region, result, threshold])
  const pixels = useMemo(() => base && applyStrokes(base, width, region, strokes),
    [base, width, region, strokes])
  useLayoutEffect(() => {
    setCount(pixels ? drawMask(layer.current, pixels) : 0)
  }, [pixels])

  function replaceOK() {
    return !strokes.length || window.confirm('此操作会清除手工修正。已下载需要保留的掩膜吗？')
  }

  function reset(next, area) {
    setAnchor(null)
    setRoi(area)
    setResult(next)
    setThreshold(50)
    setStrokes([])
    setError('')
    setVisible(true)
    choose('measure')
  }

  function changeArea(area) {
    if (area && (area.w < 8 || area.h < 8)) {
      setError('选区太小，请至少框选 8 × 8 个原图像素。')
      return
    }
    if (replaceOK()) reset(null, area)
  }

  async function run(task, file) {
    if (task !== 'check' && !replaceOK()) return
    active.current?.abort()
    const controller = new AbortController()
    active.current = controller
    const signal = controller.signal
    setBusy(task)
    setError('')
    try {
      if (task === 'check') {
        const info = await (await localRequest('/segment', signal)).json()
        if (info.ready && info.size !== 224) throw new Error('当前模型的输入尺寸不匹配。')
        if (!signal.aborted) setStatus(info)
        return
      }
      if (task === 'model') {
        const {x, y, w, h} = region
        const size = status.size
        const source = document.createElement('canvas')
        source.width = w
        source.height = h
        const ctx = source.getContext('2d')
        ctx.drawImage(image, x, y, w, h, 0, 0, w, h)
        const gray = thumbnail(ctx.getImageData(0, 0, w, h).data, w, h, size, padded)
        source.width = 0
        const response = await localRequest('/segment?probabilities=true&width=' + width +
          '&height=' + height, signal, gray)
        const buffer = await response.arrayBuffer()
        if (signal.aborted) return
        if (response.headers.get('content-type') !== 'application/octet-stream' ||
            buffer.byteLength !== size * size * 4) throw new Error('概率图格式异常，请检查本机服务版本。')
        const view = new DataView(buffer)
        const scores = Float32Array.from({length:size * size}, (_, i) => view.getFloat32(i * 4, true))
        if (!scores.every(n => Number.isFinite(n) && n >= 0 && n <= 1)) throw new Error('无效概率图。')
        const prediction = {scores, box:fit(w, h, size, padded)}
        reset(prediction, roi)
        return prediction
      } else {
        const next = await readMask(file, true)
        if (signal.aborted) return
        if (next.w !== width || next.h !== height) throw new Error('掩膜尺寸必须与原图一致，请检查图像和方向。')
        if (next.binary.every(Boolean)) throw new Error('整张掩膜都是前景，无法区分区域。')
        reset(next, null)
      }
    } catch (err) {
      if (signal.aborted) return
      if (task === 'check') setStatus(null)
      setError(err.message + (result ? ' 已保留上次结果。' : ''))
    } finally {
      if (!signal.aborted) setBusy('')
    }
  }

  useEffect(() => {
    run('check')
    return () => active.current?.abort()
  }, [])

  async function download() {
    setBusy('download')
    try {
      const blob = await encodeMask(pixels, width, height)
      const url = URL.createObjectURL(blob)
      const link = document.createElement('a')
      link.href = url
      link.download = strokes.length ? 'edited-mask.png' : 'candidate-mask.png'
      link.click()
      setTimeout(() => URL.revokeObjectURL(url), 1000)
    } catch {
      setError('无法导出灰度 PNG，请使用支持压缩流的浏览器。')
    } finally {
      setBusy('')
    }
  }

  return {layer, width, height, busy, status, error, result, region, roi, changeArea, padded, pixels, anchor,
    pick(point) {
      setAnchor(point)
      setVisible(true)
      choose('measure')
    },
    resize(value) {
      if (value === padded || (result?.scores && !replaceOK())) return
      if (result?.scores) reset(null, roi)
      setPadded(value)
    },
    tool, select(next) {
      setError('')
      setVisible(true)
      choose(next === tool ? 'measure' : next)
    },
    visible, toggle() { setVisible(!visible); choose('measure') },
    threshold, adjust(t) { setThreshold(t); setVisible(true) },
    radius, setRadius, strokes, add(stroke) { setStrokes(s => [...s, stroke]) },
    undo() { setStrokes(s => s.slice(0, -1)); setVisible(true) },
    count, download, run}
}

export default function Segment({editor: e}) {
  const input = useRef()
  const {status, result, busy, tool, roi, count, strokes} = e
  const painting = tool === 'add' || tool === 'erase'
  const full = count === e.region.w * e.region.h
  return <section className="card">
    <div className="row"><h2><ScanLine />结节候选分割</h2>
      <button className="link" disabled={!!busy} onClick={() => e.run('check')}>重新检查</button>
    </div>
    <fieldset disabled={!!busy} className="us-seg">
      <p className="small" role="status">{busy === 'check' ? '正在检查本机模型…' :
        status?.ready ? '模型已就绪 · 仅向本机发送灰度缩略图和原图尺寸' : status?.message}</p>
      <div className="us-region">
        <button className="secondary" aria-pressed={tool === 'box'} onClick={() => e.select('box')}>
          <Crop />{tool === 'box' ? '取消框选' : '框选区域'}
        </button>
        <span className="small">{roi ? roi.w + ' × ' + roi.h + ' px' : '整张原图'}</span>
        {roi && <button className="link" onClick={() => e.changeArea(null)}>恢复全图</button>}
      </div>
      {tool === 'box' && <p className="us-tip">在图上拖出矩形，保留少量周围区域。松开后点击「自动分割」。</p>}
      <div className="segmented">
        <button aria-pressed={e.padded} onClick={() => e.resize(true)}>等比例填充</button>
        <button aria-pressed={!e.padded} onClick={() => e.resize(false)}>直接拉伸</button>
      </div>
      <div className="us-buttons">
        <button className="primary" disabled={!status?.ready || tool === 'box'} onClick={() => e.run('model')}>
          {busy === 'model' ? '正在分割…' : '自动分割'}
        </button>
        <button className="secondary" onClick={() => input.current.click()}>导入掩膜</button>
        <input ref={input} type="file" hidden aria-label="选择对应的二值掩膜" accept="image/png"
          onChange={ev => {if (ev.target.files[0]) e.run('import', ev.target.files[0]); ev.target.value = ''}} />
      </div>
      {e.error && <p role="alert">{e.error}</p>}
      {result && <>
        {result.scores && <label className="us-range">分割阈值
          <input type="range" aria-label="分割阈值" min="1" max="99" value={e.threshold}
            onChange={ev => e.adjust(Number(ev.target.value))} />
          <output>{(e.threshold / 100).toFixed(2)}</output>
        </label>}
        <div className="us-mask">
          <strong>{result.scores ? '模型候选' : '手动导入'}{strokes.length ? ' · 已修正' : ''} · {count.toLocaleString()} 前景像素</strong>
          {!count && <p>没有前景，不能据此排除结节。</p>}
          {full && <p>整个区域均为前景，请核对阈值、选区和轮廓。</p>}
          <div className="us-buttons">
            <button className="link" onClick={e.toggle}>{e.visible ? '查看原图' : '显示轮廓'}</button>
            <button className="link" disabled={!count || full} onClick={e.download}><Download />下载掩膜</button>
          </div>
        </div>
        <div className="us-buttons us-edit">
          <button className="secondary" aria-pressed={tool === 'add'} onClick={() => e.select('add')}><Brush />补画</button>
          <button className="secondary" aria-pressed={tool === 'erase'} onClick={() => e.select('erase')}><Eraser />擦除</button>
          <button className="quiet" disabled={!strokes.length} onClick={e.undo}><Undo2 />撤销修正</button>
        </div>
        {painting && <label className="us-range">画笔半径
          <input type="range" aria-label="画笔半径" min="1" max={Math.max(10, Math.ceil(Math.min(e.width,e.height)/12))}
            value={e.radius} onChange={ev => e.setRadius(Number(ev.target.value))} />
          <output>{e.radius} px</output>
        </label>}
        <p className="small">{painting ? '在选区内拖动画笔，松开生效。再次点击当前工具退出。' :
          '青色为候选范围，仅供研究。'}{result.scores && ' 提高阈值会收紧模型范围，保留手工修正。'}</p>
      </>}
      {!result && <p className="small">可先框选再分割，或导入同一原图的等尺寸黑白灰度 PNG。</p>}
    </fieldset>
  </section>
}
