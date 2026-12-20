import { useRef, useState, useEffect } from 'react'
import { Minus, Plus, Maximize, Minimize, Scan, Grid2X2 } from 'lucide-react'

export async function readMask(file, binaryOnly = false) {
  if (file.size > 16 * 1024 * 1024) throw new Error('文件不能超过 16 MiB。')
  const head = new DataView(await file.slice(0, 26).arrayBuffer())
  if (
    head.byteLength < 26 ||
    head.getUint32(0) !== 0x89504e47 ||
    head.getUint32(4) !== 0x0d0a1a0a ||
    head.getUint16(24) !== 0x0800
  )
    throw new Error('请选择 8 位单通道灰度 PNG 掩膜。')
  const w = head.getUint32(16),
    h = head.getUint32(20)
  if (!w || !h || Math.max(w, h) > 16384 || w * h > 16777216) throw new Error('图像尺寸超出限制。')
  const bitmap = await createImageBitmap(file, { colorSpaceConversion: 'none' }).catch(() => {
    throw new Error('无法读取 PNG 文件。')
  })
  const canvas = document.createElement('canvas')
  canvas.width = w
  canvas.height = h
  const ctx = canvas.getContext('2d')
  ctx.drawImage(bitmap, 0, 0)
  bitmap.close()
  const image = ctx.getImageData(0, 0, w, h)
  const p = image.data
  const binary = binaryOnly ? new Uint8Array(w * h) : null
  for (let i = 0; i < p.length; i += 4) {
    if ((p[i] !== 0 && p[i] !== 255) || p[i + 3] !== 255)
      throw new Error('仅支持 0 和 255 两种像素值，请检查输入掩膜。')
    p[i + 3] = p[i]
    if (binary) binary[i / 4] = p[i]
  }
  if (binary) return {w, h, binary}
  for (let i = 0; i < p.length; i += 4) {
    if (!p[i + 3]) continue
    const y = Math.floor(i / 4 / w)
    const x = (i / 4) % w
    const edge =
      !x ||
      !y ||
      x === w - 1 ||
      y === h - 1 ||
      !p[i - 1] ||
      !p[i + 7] ||
      !p[i - w * 4 + 3] ||
      !p[i + w * 4 + 3]
    const tint = 1 - (x / w + y / h) * 0.5
    p[i] = edge ? 118 : 16 + tint * 15
    p[i + 1] = edge ? 255 : 130 + tint * 113
    p[i + 2] = edge ? 237 : 139 + tint * 68
  }
  ctx.putImageData(image, 0, 0)
  return { canvas, file, w, h }
}

export default function Viewer({ mask }) {
  const viewport = useRef()
  const canvas = useRef()
  const drag = useRef()
  const [zoom, setZoom] = useState(1)
  const [grid, setGrid] = useState(true)
  const [full, setFull] = useState(false)
  const [offset, setOffset] = useState([0, 0])
  const fit = () => {
    setZoom(1)
    setOffset([0, 0])
  }

  useEffect(() => {
    const update = () => {
      setFull(document.fullscreenElement === viewport.current)
      fit()
    }
    document.addEventListener('fullscreenchange', update)
    return () => document.removeEventListener('fullscreenchange', update)
  }, [])

  useEffect(() => {
    if (!mask) return
    const element = canvas.current
    const draw = () => {
      const { clientWidth: w, clientHeight: h } = element
      if (!w || !h) return
      const ratio = window.devicePixelRatio || 1
      element.width = w * ratio
      element.height = h * ratio
      const ctx = element.getContext('2d')
      ctx.scale(ratio, ratio)
      const scale = Math.min((w * 0.87) / mask.w, (h * 0.95) / mask.h) * zoom
      const width = mask.w * scale,
        height = mask.h * scale
      const x = (w - width) / 2 + offset[0],
        y = (h - height) / 2 + offset[1]
      ctx.shadowColor = '#22ddca45'
      ctx.shadowBlur = 18
      ctx.imageSmoothingEnabled = false
      ctx.drawImage(mask.canvas, x, y, width, height)
      ctx.shadowBlur = 0
      if (grid) {
        ctx.strokeStyle = '#84d8cf20'
        ctx.beginPath()
        for (let i = w / 2 + (offset[0] % 32) - 32 * Math.ceil(w / 64); i < w; i += 32) {
          ctx.moveTo(i + 0.5, 0)
          ctx.lineTo(i + 0.5, h)
        }
        for (let j = h / 2 + (offset[1] % 32) - 32 * Math.ceil(h / 64); j < h; j += 32) {
          ctx.moveTo(0, j + 0.5)
          ctx.lineTo(w, j + 0.5)
        }
        ctx.stroke()
        ctx.strokeStyle = '#a6ede9aa'
        ctx.setLineDash([4, 5])
        ctx.beginPath()
        ctx.moveTo(x + width / 2, 0)
        ctx.lineTo(x + width / 2, h)
        ctx.moveTo(0, y + height / 2)
        ctx.lineTo(w, y + height / 2)
        ctx.stroke()
        ctx.setLineDash([])
        ctx.strokeStyle = '#b4fff2'
        ctx.beginPath()
        ctx.arc(x + width / 2, y + height / 2, 5, 0, Math.PI * 2)
        ctx.stroke()
      }
      const length = 74 / scale
      const step = 10 ** Math.floor(Math.log10(length))
      const pixels = Math.max(1, step * (length >= 5 * step ? 5 : length >= 2 * step ? 2 : 1))
      if (w < 460) ctx.translate(-9, 85 - h)
      if (pixels * scale > 92) return
      ctx.fillStyle = '#d0e4e6'
      ctx.fillRect(22, h - 23, pixels * scale, 1)
      ctx.fillRect(22, h - 28, 1, 6)
      ctx.fillRect(22 + pixels * scale, h - 28, 1, 6)
      ctx.font = '12px monospace'
      ctx.fillText(pixels + ' px', 22, h - 34)
    }
    const observer = new ResizeObserver(draw)
    observer.observe(element)
    draw()
    return () => observer.disconnect()
  }, [mask, grid, zoom, offset])

  return (
    <div ref={viewport} className="viewport">
      <canvas
        ref={canvas}
        aria-label="掩膜前景预览"
        onPointerDown={(e) => {
          e.currentTarget.setPointerCapture(e.pointerId)
          drag.current = [e.clientX - offset[0], e.clientY - offset[1]]
        }}
        onLostPointerCapture={() => {
          drag.current = null
        }}
        onPointerMove={(e) => {
          if (drag.current) setOffset([e.clientX - drag.current[0], e.clientY - drag.current[1]])
        }}
      />
      <span className="legend">
        <i />
        前景区域
      </span>
      {mask && (
        <span className="dimensions">
          {mask.w} × {mask.h} px
        </span>
      )}
      <div className="viewTools">
        <button
          title="缩小"
          aria-label="缩小"
          disabled={zoom <= 0.5}
          onClick={() => setZoom(zoom - 0.25)}
        >
          <Minus />
        </button>
        <button className="zoom" onClick={fit} title="还原视图">
          {zoom * 100}%
        </button>
        <button title="放大" aria-label="放大" disabled={zoom >= 4} onClick={() => setZoom(zoom + 0.25)}>
          <Plus />
        </button>
        <span />
        <button
          title="显示网格"
          aria-label="显示网格"
          aria-pressed={grid}
          onClick={() => setGrid(!grid)}
        >
          <Grid2X2 />
        </button>
        <button title="适应窗口" aria-label="适应窗口" onClick={fit}>
          <Scan />
        </button>
        {document.fullscreenEnabled && (
          <button
            title="全屏切换"
            aria-label="全屏切换"
            onClick={() => (full ? document.exitFullscreen() : viewport.current.requestFullscreen())}
          >
            {full ? <Minimize /> : <Maximize />}
          </button>
        )}
      </div>
    </div>
  )
}
