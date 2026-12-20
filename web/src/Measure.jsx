import { useState, useEffect, useRef } from 'react'
import {
  ScanLine,
  FileImage,
  Upload,
  RotateCcw,
  SlidersHorizontal,
  Calculator,
  ChartNoAxesColumn,
  Grid3X3,
  SquareDashed,
  Percent,
  BookOpenText,
  ChevronRight,
  Info,
} from 'lucide-react'
import Viewer, { readMask } from './Viewer'
import { request, inputError, measurementForm } from './client'
import { Answer, Notice, Busy } from './shared'

const defaults = { height: '256', width: '256', row_mm: '0.5', col_mm: '0.5' }

function Pair({ title, labels, unit, values, update }) {
  return (
    <fieldset>
      <legend>
        {title}
        {unit === 'mm' && <small>可选</small>}
      </legend>
      <div className="pair">
        {Object.entries(labels).map(([name, label]) => (
          <label key={name}>
            {label}
            <input
              type="number"
              step={unit === 'px' ? '1' : 'any'}
              min="0"
              value={values[name]}
              aria-label={title + label}
              placeholder="未填写"
              onChange={(e) => update(name, e.target.value)}
            />
            <span>{unit}</span>
          </label>
        ))}
      </div>
    </fieldset>
  )
}

function Results({ result, query, busy, open }) {
  const f = result?.measurement
  const ratio = f && (100 * f.foreground_pixels) / (f.mask_shape[0] * f.mask_shape[1])
  const stats = [
    [Grid3X3, '前景像素数', f?.foreground_pixels.toLocaleString('en-US'), 'px'],
    [
      SquareDashed,
      '测量面积',
      f?.area_mm2?.toLocaleString('en-US', { maximumSignificantDigits: 10 }),
      'mm²',
    ],
    [Percent, '前景占比', ratio?.toFixed(2), '%'],
  ]
  return (
    <section className="card results">
      <div className="row">
        <h2>
          <ChartNoAxesColumn />
          测量结果
        </h2>
        <button className="link" disabled={!!busy || !f} onClick={query}>
          <BookOpenText />
          {busy === 'explain' ? '正在查阅…' : '查阅手册依据'}
          <ChevronRight />
        </button>
      </div>
      <div className="stats">
        {stats.map(([Icon, label, value, unit]) => (
          <div key={label} className="stat">
            <div className="symbol">
              <Icon />
            </div>
            <div>
              <div className="small">{label}</div>
              <strong>{value ?? '—'}</strong> <span>{unit}</span>
            </div>
          </div>
        ))}
      </div>
      {f && f.rule !== 'area' && (
        <p className="hint">
          <Info />
          {f.summary}
        </p>
      )}
      {!f && !busy && <p className="small">输入已更新，点击「开始测量」获取结果。</p>}
      {result?.answer && (
        <div className="explanation">
          <Answer data={result} open={open} />
        </div>
      )}
    </section>
  )
}

export default function Measure({ open }) {
  const [fields, setFields] = useState(defaults)
  const [mask, setMask] = useState(null)
  const [result, setResult] = useState(null)
  const [busy, setBusy] = useState('file')
  const [error, setError] = useState('')
  const [sample, setSample] = useState(true)
  const [over, setOver] = useState(false)
  const input = useRef()
  const results = useRef()
  const version = useRef(0)

  async function load(file) {
    if (file && busy) return
    const token = ++version.current
    setBusy('file')
    setError('')
    try {
      const demo = !file
      if (demo) {
        const response = await fetch('/sample-mask.png')
        if (!response.ok) throw new Error('示例文件加载失败。')
        file = new File([await response.blob()], 'sample-mask.png', { type: 'image/png' })
      }
      const next = await readMask(file)
      if (token !== version.current) return
      const values = demo
        ? defaults
        : { height: String(next.h), width: String(next.w), row_mm: '', col_mm: '' }
      setSample(demo)
      setMask(next)
      setFields(values)
      setResult(null)
      if (demo) {
        const measured = await request('/measure', measurementForm(file, values, false))
        if (token === version.current) setResult(measured)
      }
    } catch (e) {
      if (token === version.current) setError(e.message)
    } finally {
      if (token === version.current) setBusy('')
    }
  }

  useEffect(() => {
    load()
    return () => {
      version.current++
    }
  }, [])

  function update(name, value) {
    setFields({ ...fields, [name]: value })
    setError('')
    setResult(null)
  }

  async function submit(explain) {
    if (!mask || busy) return
    const invalid = inputError(fields)
    if (invalid) return setError(invalid)
    setError('')
    setBusy(explain ? 'explain' : 'measure')
    try {
      setResult(await request('/measure', measurementForm(mask.file, fields, explain)))
      requestAnimationFrame(() => {
        if (results.current && !results.current.closest('[hidden]'))
          results.current.scrollIntoView({ behavior: 'smooth', block: 'nearest' })
      })
    } catch (e) {
      setError(e.message)
    } finally {
      setBusy('')
    }
  }

  return (
    <>
      <div className="intro">
        <div>
          <h1>影像测量</h1>
          <p>上传二值掩膜，计算前景面积并核对手册依据。</p>
          <a href="#ultrasound" className="link">有普通 PNG 或 JPG？打开超声原图 <ChevronRight /></a>
        </div>
        <div className="actions">
          <button className="secondary" disabled={!!busy} onClick={() => load()}>
            <RotateCcw />
            载入示例
          </button>
          <button className="primary" disabled={!!busy} onClick={() => input.current.click()}>
            <Upload />
            上传掩膜
          </button>
          <input
            hidden
            type="file"
            accept="image/png"
            aria-label="选择掩膜文件"
            ref={input}
            onChange={(e) => {
              if (e.target.files[0]) load(e.target.files[0])
              e.target.value = ''
            }}
          />
        </div>
      </div>
      <Notice text={error} />
      <div className="workspace">
        <section
          className={'card preview' + (over ? ' over' : '')}
          onDragOver={(e) => {
            e.preventDefault()
            setOver(true)
          }}
          onDragLeave={() => setOver(false)}
          onDrop={(e) => {
            e.preventDefault()
            setOver(false)
            if (e.dataTransfer.files[0]) load(e.dataTransfer.files[0])
          }}
        >
          <div className="row">
            <h2>
              <ScanLine />
              掩膜预览
            </h2>
            {mask && (
              <span className="filename">
                <FileImage />
                <span title={mask.file.name}>{mask.file.name}</span>
                {sample && <small>合成示例</small>}
              </span>
            )}
          </div>
          <Viewer key={version.current} mask={mask} />
        </section>
        <form
          className="card params"
          noValidate
          onSubmit={(e) => {
            e.preventDefault()
            submit(false)
          }}
        >
          <div className="row">
            <h2>
              <SlidersHorizontal />
              测量参数
            </h2>
            <button
              type="button"
              className="quiet"
              disabled={!!busy || !mask}
              onClick={() => {
                setFields(
                  sample
                    ? defaults
                    : { height: String(mask.h), width: String(mask.w), row_mm: '', col_mm: '' },
                )
                setError('')
                setResult(null)
              }}
            >
              <RotateCcw />
              重置
            </button>
          </div>
          <fieldset disabled={!!busy} className="settings">
            <Pair
              title="源图像尺寸"
              labels={{ height: '高', width: '宽' }}
              unit="px"
              values={fields}
              update={update}
            />
            <Pair
              title="像素间距"
              labels={{ row_mm: '行', col_mm: '列' }}
              unit="mm"
              values={fields}
              update={update}
            />
            <p className="hint">
              <Info />
              间距留空时仅统计像素，不换算实际面积。
            </p>
            <button className="primary run" disabled={!mask || !!busy}>
              {busy ? (
                <Busy text={busy === 'explain' ? '正在查阅手册' : '正在处理'} />
              ) : (
                <>
                  <Calculator />
                  开始测量
                </>
              )}
            </button>
          </fieldset>
        </form>
      </div>
      <div ref={results}>
        <Results result={result} query={() => submit(true)} busy={busy} open={open} />
      </div>
    </>
  )
}
