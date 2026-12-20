export function selection(a, b) {
  const x = Math.round(Math.min(a.x, b.x))
  const y = Math.round(Math.min(a.y, b.y))
  return {x, y, w: Math.round(Math.max(a.x, b.x)) - x, h: Math.round(Math.max(a.y, b.y)) - y}
}

// Ignore padded rows and columns, including at the edges of the selection.
export function restore(scores, box, roi, width, height, threshold) {
  const output = new Uint8Array(width * height)
  const cols = Int32Array.from({length: roi.w}, (_, x) =>
    box.left + Math.floor((x + 0.5) * box.w / roi.w))
  for (let y = 0; y < roi.h; y++) {
    const row = (box.top + Math.floor((y + 0.5) * box.h / roi.h)) * box.size
    const start = (roi.y + y) * width + roi.x
    for (let x = 0; x < roi.w; x++) {
      if (scores[row + cols[x]] >= threshold) output[start + x] = 255
    }
  }
  return output
}

// Fill horizontal spans, joining successive samples even during fast strokes.
export function applyStrokes(base, width, roi, strokes) {
  if (!strokes.length) return base
  const mask = base.slice()
  for (const {points, radius, value} of strokes) {
    function stamp(cx, cy) {
      const top = Math.max(roi.y, Math.ceil(cy - radius - 0.5))
      const end = Math.min(roi.y + roi.h, Math.floor(cy + radius - 0.5) + 1)
      for (let y = top; y < end; y++) {
        const reach = Math.sqrt(Math.max(0, radius ** 2 - (y + 0.5 - cy) ** 2))
        const x0 = Math.max(roi.x, Math.ceil(cx - reach - 0.5))
        const x1 = Math.min(roi.x + roi.w, Math.floor(cx + reach - 0.5) + 1)
        if (x1 > x0) mask.fill(value, y * width + x0, y * width + x1)
      }
    }
    stamp(points[0].x, points[0].y)
    for (let i = 1; i < points.length; i++) {
      const a = points[i - 1], b = points[i]
      const dx = b.x - a.x, dy = b.y - a.y
      const steps = Math.ceil(Math.hypot(dx, dy) / Math.max(1, radius / 3))
      for (let j = 1; j <= steps; j++) stamp(a.x + dx * j / steps, a.y + dy * j / steps)
    }
  }
  return mask
}

export function drawMask(canvas, pixels) {
  const {width, height} = canvas
  const ctx = canvas.getContext('2d')
  const layer = ctx.createImageData(width, height)
  const p = layer.data
  let count = 0
  for (let i = 0; i < pixels.length; i++) {
    if (!pixels[i]) continue
    count++
    const edge = i % width === 0 || i % width === width - 1 ||
      !pixels[i - 1] || !pixels[i + 1] || !pixels[i - width] || !pixels[i + width]
    p[4 * i] = edge ? 118 : 18
    p[4 * i + 1] = edge ? 255 : 220
    p[4 * i + 2] = edge ? 237 : 200
    p[4 * i + 3] = edge ? 255 : 66
  }
  ctx.putImageData(layer, 0, 0)
  return count
}

// Canvas exports RGBA. Preserve 8-bit grayscale for the measurement tool.
function uint32(n) {
  const bytes = new Uint8Array(4)
  new DataView(bytes.buffer).setUint32(0, n)
  return bytes
}

function chunk(type, bytes) {
  const tag = new TextEncoder().encode(type)
  let crc = 0xffffffff
  for (const data of [tag, bytes]) {
    for (const value of data) {
      crc ^= value
      for (let bit = 0; bit < 8; bit++) crc = (crc >>> 1) ^ (crc & 1 ? 0xedb88320 : 0)
    }
  }
  return [uint32(bytes.length), tag, bytes, uint32(~crc)]
}

export async function encodeMask(pixels, width, height) {
  const header = Uint8Array.of(...uint32(width), ...uint32(height), 8, 0, 0, 0, 0)
  const lines = new Uint8Array((width + 1) * height)
  for (let y = 0; y < height; y++) {
    lines.set(pixels.subarray(y * width, (y + 1) * width), y * (width + 1) + 1)
  }
  const stream = new Blob([lines]).stream().pipeThrough(new CompressionStream('deflate'))
  const data = new Uint8Array(await new Response(stream).arrayBuffer())
  return new Blob([Uint8Array.of(137,80,78,71,13,10,26,10), ...chunk('IHDR', header),
    ...chunk('IDAT', data), ...chunk('IEND', new Uint8Array())], {type: 'image/png'})
}
