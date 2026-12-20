import { useLayoutEffect, useRef, useState } from 'react'
import { ImagePlus, Ruler, ZoomIn, ZoomOut, Undo2, X, Scan } from 'lucide-react'
import { Notice } from './shared'
import Segment, { useSegment } from './Segment'
import MaskLayer from './MaskLayer'
import { GeometryLines, GeometryPanel, useGeometry } from './GeometryPanel'
import { FeaturePanel, SpotMarkers } from './FeaturePanel'
import ImageAgent from './ImageAgent'
import VisionChat from './VisionChat'
import { SaveTask } from './Tasks'
import { checkFormat, distance, imagePoint, mmPerPixel } from './calipers'
import './ultrasound.css'

function Mark({ points, image, label, color }) {
  const coords = points.map(p => ({
    x: (100 * p.x / image.width) + '%',
    y: (100 * p.y / image.height) + '%',
  }))
  const [a, b] = coords
  return <g stroke={color} fill={color} strokeWidth="2">
    {b && <line x1={a.x} y1={a.y} x2={b.x} y2={b.y} />}
    {coords.map((p, i) => <circle key={i} cx={p.x} cy={p.y} r="4" stroke="#092434" />)}
    <text x={a.x} y={a.y} dx={points[0].x > image.width * 0.9 ? -22 : 8}
      dy={points[0].y < image.height * 0.12 ? 18 : -7} stroke="#092434" strokeWidth="3"
      paintOrder="stroke" fontWeight="bold">{label}</text>
  </g>
}

function Desk({ photo, catalog, narrow }) {
  const {image, file, version} = photo
  const saved = photo.data
  const draftRef = useRef(null)
  const canvas = useRef()
  const frame = useRef()
  const [zoom, setZoom] = useState(1)
  const [lines, setLines] = useState(saved?.lines ?? [])
  const [start, setStart] = useState(null)
  const [tool, setTool] = useState('measure')
  const calibrating = tool === 'calibrate'
  const [reference, setReference] = useState(saved?.reference ?? null)
  const [length, setLength] = useState(saved?.length ?? '')
  const [warning, setWarning] = useState('')
  const editor = useSegment(image, tool, choose, saved?.segment)
  const scale = mmPerPixel(reference, length)
  const geometry = useGeometry(editor, canvas)
  const [spots, setSpots] = useState(false)
  const [spot, setSpot] = useState(null)
  const active = spot?.result === geometry ? spot.index : 0
  const [hidden, setHidden] = useState(false)

  async function snapshot() {
    const {result, roi, padded, threshold, strokes, anchor} = editor
    const segment = {result, roi, padded, threshold, strokes, anchor}
    const draft = draftRef.current
    const summary = [image.width + ' × ' + image.height + ' px',
      result?.scores ? '阈值 ' + (threshold / 100).toFixed(2) : result ? '导入掩膜' : '',
      geometry?.area ? '选区 ' + geometry.area + ' px²' : '',
      lines.length ? lines.length + ' 条量距' : '', draft ? '含草稿' : ''].filter(Boolean).join(' · ')
    // Detach from the original file on disk. Do not persist its path or file name.
    const blob = saved?.file || new Blob([await file.arrayBuffer()], {type:file.type})
    return {summary, data:{file:blob, width:image.width, height:image.height, lines, reference,
      length, segment, geometry, draft}}
  }

  useLayoutEffect(() => {
    const ctx = canvas.current.getContext('2d')
    ctx.clearRect(0, 0, image.width, image.height)
    ctx.drawImage(image, 0, 0)
  }, [image])

  function changeZoom(next) {
    const box = frame.current
    const x = (box.scrollLeft + box.clientWidth / 2) / box.scrollWidth
    const y = (box.scrollTop + box.clientHeight / 2) / box.scrollHeight
    setZoom(next)
    requestAnimationFrame(() => {
      box.scrollLeft = x * box.scrollWidth - box.clientWidth / 2
      box.scrollTop = y * box.scrollHeight - box.clientHeight / 2
    })
  }

  function choose(next) {
    setStart(null)
    setWarning('')
    setTool(next)
  }

  function mode(calibrate) {
    choose(calibrate ? 'calibrate' : 'measure')
  }

  function place(event) {
    const point = imagePoint(event.clientX, event.clientY, event.currentTarget.getBoundingClientRect(),
      image.width, image.height)
    if (tool === 'pick') {
      if (point.x < image.width && point.y < image.height &&
          editor.pixels?.[Math.floor(point.y) * image.width + Math.floor(point.x)]) {
        setHidden(false)
        editor.pick(point)
      }
      return
    }
    if (tool !== 'measure' && !calibrating) return
    setWarning('')
    if (!start) return setStart(point)
    const pair = [start, point]
    if (distance(pair) < 1) return setWarning('两点太近，请重新选择终点。')
    if (calibrating) {
      setReference(pair)
      setLength('')
      mode(false)
    } else {
      setLines([...lines, pair])
      setStart(null)
    }
  }

  return <>
  <ImageAgent editor={editor} geometry={geometry} scale={scale} catalog={catalog} narrow={narrow}
    draftRef={draftRef} savedDraft={saved?.draft} />
  <div className="workspace">
    <section className="card">
      <div className="row">
        <h2><Scan />图像预览</h2>
        <SaveTask kind="ultrasound" initial={version} snapshot={snapshot}
          disabled={!!editor.busy || !!start || (!!editor.result && !geometry)} />
        <VisionChat image={image} editor={editor} geometry={geometry} scale={scale} narrow={narrow} />
      </div>
      <div className="us-frame" ref={frame}>
        <div className="us-plane" style={{width: zoom * 100 + '%'}} onClick={place}>
          <canvas ref={canvas} width={image.width} height={image.height} aria-label="超声原图预览" />
          <canvas className="us-overlay" ref={editor.layer} width={image.width} height={image.height}
            style={{display:editor.result && editor.visible ? 'block' : 'none'}} aria-hidden="true" />
          <svg aria-hidden="true">
            {editor.visible && !hidden && <GeometryLines result={geometry} image={image} />}
            {editor.visible && spots && <SpotMarkers image={image} active={active} bright={geometry?.features?.bright} />}
            {lines.map((pair, i) => <Mark key={i} image={image} points={pair} label={i + 1} color="#43ffe0" />)}
            {reference && <Mark image={image} points={reference} label="尺" color="#ffd070" />}
            {start && <Mark image={image} points={[start]} label={calibrating ? '尺' : lines.length + 1}
              color={calibrating ? '#ffd070' : '#43ffe0'} />}
          </svg>
          <MaskLayer key={tool} editor={editor} />
        </div>
      </div>
      <div className="us-bar">
        <span className="small">{image.width} × {image.height} px</span>
        <button aria-label="缩小原图" disabled={zoom <= 1} onClick={() => changeZoom(zoom - 0.5)}><ZoomOut /></button>
        <button title="恢复初始缩放" onClick={() => changeZoom(1)}>{zoom * 100}%</button>
        <button aria-label="放大原图" disabled={zoom >= 4} onClick={() => changeZoom(zoom + 0.5)}><ZoomIn /></button>
        <button disabled={!start && !lines.length} onClick={() => {
          if (start) setStart(null)
          else setLines(lines.slice(0, -1))
          setWarning('')
        }}><Undo2 />撤销量距</button>
      </div>
      {editor.result && <GeometryPanel editor={editor} result={geometry} scale={scale}
        reference={reference} hidden={hidden} toggle={() => setHidden(!hidden)} />}
    </section>
    <div className="us-tools">
    <Segment editor={editor} />
    {geometry?.features && <FeaturePanel result={geometry} image={image} visible={editor.visible}
      spots={spots} toggle={() => {setSpot(null); setSpots(!spots)}} active={active}
      next={() => setSpot({result:geometry, index:(active+1) % geometry.features.bright.points.length})} />}
    <section className="card">
      <div className="row"><h2><Ruler />手动量距</h2>
        <button className="quiet" onClick={() => {
          mode(false)
          setLines([])
          setReference(null)
          setLength('')
        }}>清空标记</button>
      </div>
      <div className="us-panel">
        <div className="segmented">
          <button aria-pressed={tool === 'measure'} onClick={() => mode(false)}>两点量距</button>
          <button aria-pressed={calibrating} onClick={() => mode(true)}>标定比例</button>
        </div>
        <p role="status">{tool !== 'measure' && !calibrating ? '点击「两点量距」即可退出分割编辑。' : warning || (calibrating
          ? (start ? '点击参考线的终点，再填入已知长度。' : '请点击已知长度的参考线起点。')
          : (start ? '再点一下终点，即可显示距离。' : '在图上依次点击起点和终点，可连续测量。'))}</p>
        {reference && <div className="us-scale">
          <label>参考线 {distance(reference).toFixed(1)} px 对应的长度（mm）
            <input type="number" min="0" step="any" value={length} placeholder="输入已知长度"
              onChange={e => setLength(e.target.value)} />
          </label>
          <button className="link" onClick={() => {setReference(null); setLength(''); mode(false)}}>移除标定</button>
        </div>}
        <p className="small">{scale ? '已按参考线等比例换算，结果仅供演示。' :
          '当前仅显示像素。只有确认原图等比例、刻度和单位明确时，才可标定。'}</p>
        <h3>测量记录 · {lines.length}</h3>
        <div aria-live="polite">
          {!lines.length && <p className="small">尚未完成量距</p>}
          {lines.map((line, i) => <div key={i} className="us-reading">
            <b>{i + 1}</b>
            <span>{distance(line).toFixed(1)} px</span>
            {scale && <strong>≈ {(distance(line) * scale).toFixed(2)} mm</strong>}
            <button aria-label={'删除测量 ' + (i + 1)} onClick={() => setLines(lines.filter((_, j) => i !== j))}><X /></button>
          </div>)}
        </div>
      </div>
    </section>
    </div>
  </div>
  </>
}

export default function Ultrasound({ catalog, narrow, resume, consumeResume }) {
  const [photo, setPhoto] = useState(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const input = useRef()
  const version = useRef(0)
  useLayoutEffect(() => () => photo?.image.close(), [photo])
  useLayoutEffect(() => {
    if (!resume) return
    consumeResume()
    if (busy) return setError('图片正在加载，请稍后从历史重新打开。')
    if (!photo || window.confirm('打开历史版本会替换当前图片，未保存的修改会丢失。继续吗？')) {
      open(resume.data.file, resume)
    }
  }, [resume])

  async function open(file, saved) {
    if (!file || busy) return
    setBusy(true)
    setError('')
    try {
      await checkFormat(file)
      const image = await createImageBitmap(file).catch(() => {
        throw new Error('无法解码这张图片，请检查文件是否完整。')
      })
      if (image.width * image.height > 16777216 || Math.max(image.width, image.height) > 16384) {
        image.close()
        throw new Error('图片过大，请选择不超过 1677 万像素的原图。')
      }
      if (saved && (saved.data.width !== image.width || saved.data.height !== image.height)) {
        image.close()
        throw new Error('保存的原图尺寸与记录不一致，已停止恢复。')
      }
      setPhoto({ image, file, data:saved?.data, version:saved?.temporary ? null : saved, id: ++version.current })
    } catch (err) {
      setError(err.message)
    } finally {
      setBusy(false)
    }
  }

  return <div className="us" onDragOver={e => e.preventDefault()} onDrop={e => {
    e.preventDefault()
    open(e.dataTransfer.files[0])
  }}>
    <div className="intro">
      <div>
        <h1>超声原图</h1>
        <p>{photo?.version ? '正在编辑「' + photo.version.title + '」，修改后请另存版本。' :
          '请使用脱敏图片。当前自动分割工具仅适用于甲状腺超声，影像分析在本机完成。'}</p>
      </div>
      <div className="actions">
        <input ref={input} hidden type="file" aria-label="选择超声图片" accept="image/png,image/jpeg"
          onChange={e => {open(e.target.files[0]); e.target.value = ''}} />
        {photo && <button className="secondary" onClick={() => setPhoto(null)}>移除图片</button>}
        <button className="primary" disabled={busy} onClick={() => input.current.click()}>
          <ImagePlus />{photo ? '更换图片' : '选择图片'}
        </button>
      </div>
    </div>
    <Notice text={error && photo ? error + ' 当前仍显示上一张图片。' : error} />
    {photo ? <Desk key={photo.id} photo={photo} catalog={catalog} narrow={narrow} /> :
      <section className="card us-empty">
        <button disabled={busy} onClick={() => input.current.click()}>
          <ImagePlus /><strong>{busy ? '正在读取…' : '点击选择或将超声原图拖到这里'}</strong>
          <span>PNG / JPG · 单张不超过 16 MiB</span>
        </button>
        <p>打开图片后，框选目标即可一键分割、测量和提取特征。</p>
      </section>}
  </div>
}
