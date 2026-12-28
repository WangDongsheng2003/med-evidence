import { fit, thumbnail } from './thumbnail.js'

async function localRequest(path, signal, body) {
  if (!['localhost', '127.0.0.1', '[::1]'].includes(location.hostname)) {
    throw new Error('请通过本机地址打开工作台。')
  }
  const timeout=AbortSignal.timeout(body?120000:15000)
  const response = await fetch(path, {
    method: body ? 'POST' : 'GET', body, signal:signal?AbortSignal.any([signal,timeout]):timeout, mode: 'same-origin', redirect: 'error',
    cache: 'no-store',
    headers: body ? {'Content-Type': 'application/octet-stream', 'X-Med-Evidence': 'local'} : {},
  }).catch(() => {
    signal?.throwIfAborted()
    throw new Error(timeout.aborted?'分割服务响应超时，请检查本机模型。':'无法连接本机分割服务。')
  })
  if (!response.ok) {
    const data = await response.json().catch(() => null)
    throw new Error(typeof data?.detail === 'string' ? data.detail : '分割接口不可用，请检查工作台版本。')
  }
  return response
}

export async function segmentStatus(signal) {
  const info = await (await localRequest('/segment', signal)).json()
  if (info.ready && info.size !== 224) throw new Error('当前模型的输入尺寸不匹配。')
  return info
}

export async function predict(image, region, padded, status, signal) {
  const {width, height} = image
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
  signal.throwIfAborted()
  if (response.headers.get('content-type') !== 'application/octet-stream' ||
      buffer.byteLength !== size * size * 4) throw new Error('概率图格式异常，请检查本机服务版本。')
  const view = new DataView(buffer)
  const scores = Float32Array.from({length:size * size}, (_, i) => view.getFloat32(i * 4, true))
  if (!scores.every(n => Number.isFinite(n) && n >= 0 && n <= 1)) throw new Error('无效概率图。')
  return {scores, box:fit(w, h, size, padded)}
}
