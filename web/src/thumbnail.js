// Sample original pixels, never the zoomed display or annotations.
export function thumbnail(rgba, width, height, size) {
  const result = new Uint8Array(size * size)
  function gray(x, y) {
    const i = (y * width + x) * 4
    const value = 0.299 * rgba[i] + 0.587 * rgba[i+1] + 0.114 * rgba[i+2]
    return Math.round(value * rgba[i+3] / 255)
  }
  function axis(i, length) {
    const p = Math.max(0, (i + 0.5) * length / size - 0.5)
    const lo = Math.floor(p)
    return [lo, Math.min(lo + 1, length - 1), p - lo]
  }
  const cols = Array.from({length: size}, (_, i) => axis(i, width))
  for (let y = 0; y < size; y++) {
    const [top, bottom, fy] = axis(y, height)
    for (let x = 0; x < size; x++) {
      const [left, right, fx] = cols[x]
      const a = gray(left, top) * (1 - fx) + gray(right, top) * fx
      const b = gray(left, bottom) * (1 - fx) + gray(right, bottom) * fx
      result[y * size + x] = Math.round(a * (1 - fy) + b * fy)
    }
  }
  return result
}
