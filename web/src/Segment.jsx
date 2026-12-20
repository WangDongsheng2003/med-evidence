import { useEffect, useRef, useState } from 'react'
import { ScanLine, Download } from 'lucide-react'
import { thumbnail } from './thumbnail'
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

export default function Segment({image, show, visible}) {
  const input = useRef()
  const active = useRef()
  const [busy, setBusy] = useState('')
  const [status, setStatus] = useState(null)
  const [mask, setMask] = useState(null)
  const [error, setError] = useState('')

  async function run(task, file) {
    active.current?.abort()
    const controller = new AbortController()
    active.current = controller
    const signal = controller.signal
    setBusy(task)
    setError('')
    if (task !== 'check') {
      setMask(null)
      show(null)
    }
    try {
      if (task === 'check') {
        const info = await (await localRequest('/segment', signal)).json()
        if (info.ready && info.size !== 224) throw new Error('当前模型的输入尺寸不匹配。')
        if (!signal.aborted) setStatus(info)
        return
      }
      if (task === 'model') {
        const { width, height } = image
        const source = document.createElement('canvas')
        source.width = width
        source.height = height
        const ctx = source.getContext('2d')
        ctx.drawImage(image, 0, 0)
        const pixels = thumbnail(ctx.getImageData(0, 0, width, height).data, width, height, status.size)
        source.width = 0
        const response = await localRequest('/segment?width=' + width + '&height=' + height, signal, pixels)
        file = new File([await response.blob()], 'candidate-mask.png', {type: 'image/png'})
      }
      const next = await readMask(file, true)
      if (signal.aborted) return
      if (next.w !== image.width || next.h !== image.height) {
        throw new Error('掩膜尺寸必须与原图一致，请检查图像和方向。')
      }
      if (next.count === next.w * next.h) throw new Error('整张掩膜都是前景，无法区分区域。')
      setMask({...next, generated: task === 'model'})
      if (next.count) show(next.canvas)
    } catch (err) {
      if (signal.aborted) return
      if (task !== 'import') setStatus(null)
      setError(err.message)
    } finally {
      if (!signal.aborted) setBusy('')
    }
  }

  useEffect(() => {
    run('check')
    return () => active.current?.abort()
  }, [])

  function download() {
    const url = URL.createObjectURL(mask.file)
    const link = document.createElement('a')
    link.href = url
    link.download = 'candidate-mask.png'
    link.click()
    setTimeout(() => URL.revokeObjectURL(url), 1000)
  }

  return <section className="card">
    <div className="row"><h2><ScanLine />结节候选分割</h2>
      <button className="link" disabled={!!busy} onClick={() => run('check')}>重新检查</button>
    </div>
    <div className="us-seg">
      <p className="small" role="status">{busy === 'check' ? '正在检查本机模型…' :
        status?.ready ? '模型已就绪。点击后仅将灰度缩略图和原图尺寸发送至本机服务。' : status?.message}</p>
      <div className="us-buttons">
        <button className="primary" disabled={!!busy || !status?.ready} onClick={() => run('model')}>
          {busy === 'model' ? '正在分割…' : '自动分割'}
        </button>
        <button className="secondary" disabled={!!busy} onClick={() => input.current.click()}>导入掩膜</button>
        <input ref={input} type="file" hidden aria-label="选择对应的二值掩膜" accept="image/png"
          onChange={e => {if (e.target.files[0]) run('import', e.target.files[0]); e.target.value = ''}} />
      </div>
      {error && <p role="alert">{error}</p>}
      {mask && <div className="us-mask">
        <strong>{mask.generated ? '模型候选' : '手动导入'} · {mask.count.toLocaleString()} 前景像素</strong>
        {mask.count ? <>
          <p>青色为掩膜范围。请核对原图，可能有多处区域或误分割。</p>
          <div className="us-buttons">
            <button className="link" onClick={() => show(visible ? null : mask.canvas)}>
              {visible ? '查看原图' : '显示轮廓'}
            </button>
            {mask.generated && <button className="link" onClick={download}><Download />下载掩膜</button>}
          </div>
        </> : <p>当前掩膜没有前景，不能据此排除结节。</p>}
      </div>}
      <p className="small">仅供研究。导入时请用同一张原图对应的等尺寸黑白灰度 PNG。</p>
    </div>
  </section>
}
