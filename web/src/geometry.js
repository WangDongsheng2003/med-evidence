import { extractFeatures } from './imageFeatures.js'

// Pixel (x,y) occupies [x,x+1] × [y,y+1]. Traverse grid boundaries
// from the centroid, stopping at the first exit from the selected region.
function ray(data, width, height, center, dx, dy) {
  const sx = Math.sign(dx), sy = Math.sign(dy)
  let x = Math.floor(center.x + dx * 1e-8)
  let y = Math.floor(center.y + dy * 1e-8)
  let t = 0
  while (x >= 0 && x < width && y >= 0 && y < height && data[y * width + x] === 2) {
    const tx = sx ? (x + (sx > 0 ? 1 : 0) - center.x) / dx : Infinity
    const ty = sy ? (y + (sy > 0 ? 1 : 0) - center.y) / dy : Infinity
    t = Math.min(tx, ty)
    if (tx <= t + 1e-9) x += sx
    if (ty <= t + 1e-9) y += sy
  }
  return t > 0 ? {x: center.x + t * dx, y: center.y + t * dy} : null
}

function axes(data, width, height, center, angle) {
  const u = Math.cos(angle), v = Math.sin(angle)
  const result = []
  for (let [dx, dy] of [[u, v], [-v, u]]) {
    if (Math.abs(dx) < 1e-12) dx = 0
    if (Math.abs(dy) < 1e-12) dy = 0
    const a = ray(data, width, height, center, -dx, -dy)
    const b = ray(data, width, height, center, dx, dy)
    if (!a || !b) return null
    result.push({a, b, length: Math.hypot(a.x - b.x, a.y - b.y)})
  }
  return result.sort((a,b) => b.length - a.length)
}

// Four-connected components. Keep one reusable queue instead of collecting
// every component or constructing a JS object for each foreground pixel.
export function measureRegion(pixels, width, height, roi, anchor = null, gray = null) {
  const data = new Uint8Array(pixels.length)
  for (let y = roi.y; y < roi.y + roi.h; y++) {
    const offset = y * width + roi.x
    data.set(pixels.subarray(offset, offset + roi.w), offset)
  }
  const queue = new Uint32Array(roi.w * roi.h)
  function flood(seed, from, to) {
    let tail = 0
    function push(i) {
      if (data[i] !== from) return
      data[i] = to
      queue[tail++] = i
    }
    push(seed)
    for (let head = 0; head < tail; head++) {
      const i = queue[head]
      if (i % width) push(i - 1)
      if (i % width !== width - 1) push(i + 1)
      push(i - width)
      push(i + width)
    }
    return tail
  }

  let components = 0, total = 0, largest = 0, seed = -1
  for (let y = roi.y; y < roi.y + roi.h; y++) {
    const end = y * width + roi.x + roi.w
    for (let i = y * width + roi.x; i < end; i++) {
      if (data[i] !== 255) continue
      const n = flood(i, 255, 1)
      components++
      total += n
      if (n > largest) { largest = n; seed = i }
    }
  }
  const summary = {components, total}
  if (!total) return {...summary, issue:'empty'}
  if (total === roi.w * roi.h) return {...summary, issue:'full'}
  if (anchor) {
    seed = Math.floor(anchor.y) * width + Math.floor(anchor.x)
    if (anchor.x < 0 || anchor.x >= width || anchor.y < 0 || anchor.y >= height || data[seed] !== 1)
      return {...summary, issue:'missing'}
  }
  const area = flood(seed, 1, 2)
  let sumX = 0, sumY = 0, perimeter = 0
  let left = width, right = 0, top = height, bottom = 0
  for (let k = 0; k < area; k++) {
    const i = queue[k], x = i % width, y = Math.floor(i / width)
    sumX += x
    sumY += y
    if (!x || data[i-1] !== 2) perimeter++
    if (x === width-1 || data[i+1] !== 2) perimeter++
    if (data[i-width] !== 2) perimeter++
    if (data[i+width] !== 2) perimeter++
    left = Math.min(left, x)
    top = Math.min(top, y)
    right = Math.max(right, x+1)
    bottom = Math.max(bottom, y+1)
  }
  const mx = sumX / area, my = sumY / area
  const center = {x: mx + 0.5, y: my + 0.5}
  let xx = 0, yy = 0, xy = 0
  for (let k = 0; k < area; k++) {
    const i = queue[k], dx = i % width - mx, dy = Math.floor(i / width) - my
    xx += dx * dx
    yy += dy * dy
    xy += dx * dy
  }
  // Principal directions of the foreground pixel centres. For an isotropic
  // shape, use the image axes to avoid a rotation caused by rounding noise.
  const angle = Math.hypot(xx-yy, 2*xy) <= 1e-10 * (xx+yy) ? 0 : Math.atan2(2*xy, xx-yy) / 2
  const lines = area < 3 ? null : axes(data, width, height, center, angle)
  const touchesEdge = left === roi.x || top === roi.y || right === roi.x+roi.w || bottom === roi.y+roi.h
  const bounds = {left, right, top, bottom}
  const features = gray?.length === pixels.length
    ? extractFeatures(data, gray, width, roi, queue, area, bounds) : null
  return {...summary, area, perimeter, center, touchesEdge, lines, bounds, features,
    ratio: lines ? lines[0].length / lines[1].length : null,
    circularity: 4 * Math.PI * area / (perimeter * perimeter)}
}

export function dimensions(result, scale = 1) {
  if (!result?.area || !(scale > 0) || !Number.isFinite(scale)) return null
  const values = {
    long: result.lines ? result.lines[0].length * scale : null,
    short: result.lines ? result.lines[1].length * scale : null,
    area: result.area * scale * scale,
    perimeter: result.perimeter * scale,
  }
  return Object.values(values).every(n => n === null || (n > 0 && Number.isFinite(n))) ? values : null
}
