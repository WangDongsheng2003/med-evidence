// Sample original pixels, never the zoomed display or annotations.
export function fit(width, height, size, padded) {
  const scale = size / Math.max(width, height)
  const w = padded ? Math.max(1, Math.round(width * scale)) : size
  const h = padded ? Math.max(1, Math.round(height * scale)) : size
  return {w, h, left: Math.floor((size - w) / 2), top: Math.floor((size - h) / 2), size}
}

export function thumbnail(rgba, width, height, size, padded = false) {
  const box = fit(width, height, size, padded)
  const result = new Uint8Array(size * size)
  function gray(x, y) {
    const i = (y * width + x) * 4
    const value = 0.299 * rgba[i] + 0.587 * rgba[i+1] + 0.114 * rgba[i+2]
    return Math.round(value * rgba[i+3] / 255)
  }
  function axis(i, length, target) {
    const p = Math.max(0, (i + 0.5) * length / target - 0.5)
    const lo = Math.floor(p)
    return [lo, Math.min(lo + 1, length - 1), p - lo]
  }
  const cols = Array.from({length: box.w}, (_, i) => axis(i, width, box.w))
  for (let y = 0; y < box.h; y++) {
    const [top, bottom, fy] = axis(y, height, box.h)
    for (let x = 0; x < box.w; x++) {
      const [left, right, fx] = cols[x]
      const a = gray(left, top) * (1 - fx) + gray(right, top) * fx
      const b = gray(left, bottom) * (1 - fx) + gray(right, bottom) * fx
      result[(y + box.top) * size + x + box.left] = Math.round(a * (1 - fy) + b * fy)
    }
  }
  return result
}
