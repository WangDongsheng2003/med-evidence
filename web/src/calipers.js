export function imagePoint(x, y, rect, width, height) {
  const fraction = (n) => Math.max(0, Math.min(1, n))
  return {
    x: fraction((x - rect.left) / rect.width) * width,
    y: fraction((y - rect.top) / rect.height) * height,
  }
}

export function distance([a, b]) {
  return Math.hypot(b.x - a.x, b.y - a.y)
}

export function mmPerPixel(reference, length) {
  const mm = Number(length)
  if (!reference || !Number.isFinite(mm) || mm <= 0 || distance(reference) < 1) return null
  const ratio = mm / distance(reference)
  return ratio > 0 && Number.isFinite(ratio) ? ratio : null
}

export async function checkFormat(file) {
  if (file.size > 16 * 1024 * 1024) throw new Error('请使用不超过 16 MiB 的图片。')
  const head = new DataView(await file.slice(0, 8).arrayBuffer())
  if (head.byteLength === 8 && (
    (head.getUint32(0) === 0x89504e47 && head.getUint32(4) === 0x0d0a1a0a) ||
    (head.getUint16(0) === 0xffd8 && head.getUint8(2) === 0xff)
  )) return
  throw new Error('请选择 PNG 或 JPG 原图，暂不支持 DICOM、PDF 或其他格式。')
}
