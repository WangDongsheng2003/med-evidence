// Displayed pixel intensities, with the same black background as the model input.
export function grayscale(rgba) {
  const values = new Uint8Array(rgba.length / 4)
  for (let i = 0; i < values.length; i++) {
    const k = i * 4
    const v = 0.299 * rgba[k] + 0.587 * rgba[k+1] + 0.114 * rgba[k+2]
    values[i] = Math.round(v * rgba[k+3] / 255)
  }
  return values
}

// Only the leftmost and rightmost cell corners at each y can affect the hull.
function hullArea(left, right) {
  const points = []
  for (let y = 0; y < right.length; y++) {
    if (right[y] > left[y]) points.push([left[y],y], [right[y],y])
  }
  function chain(vertices) {
    const stack = []
    for (const p of vertices) {
      while (stack.length >= 2) {
        const b = stack[stack.length-1], a = stack[stack.length-2]
        if ((b[0]-a[0])*(p[1]-a[1]) > (b[1]-a[1])*(p[0]-a[0])) break
        stack.pop()
      }
      stack.push(p)
    }
    stack.pop()
    return stack
  }
  const polygon = chain(points).concat(chain(points.reverse()))
  let twice = 0, prev = polygon.at(-1)
  for (const p of polygon) {
    twice += prev[0]*p[1] - p[0]*prev[1]
    prev = p
  }
  return Math.abs(twice) / 2
}

// The worker owns the labels and queue. Reuse them after geometry is complete.
// Label 2 is the selected region. 3 means visited by the bright-pixel search.
function brightGroups(data, gray, width, bounds, queue, threshold) {
  const {left, right, top, bottom} = bounds
  const minArea = 3, maxArea = 100, limit = 20
  const points = []
  let count = 0
  for (let y = top; y < bottom; y++) {
    for (let x = left; x < right; x++) {
      const seed = y*width+x
      if (data[seed] !== 2 || gray[seed] < threshold) continue
      let tail = 1, sumX = 0, sumY = 0, peak = 0, edge = false
      queue[0] = seed
      data[seed] = 3
      for (let head = 0; head < tail; head++) {
        const i = queue[head]
        const cx = i % width, cy = Math.floor(i / width)
        sumX += cx + 0.5
        sumY += cy + 0.5
        peak = Math.max(peak, gray[i])
        for (let dy = -1; dy <= 1; dy++) {
          for (let dx = -1; dx <= 1; dx++) {
            const j = i + dy*width + dx
            if (cx+dx < left || cx+dx >= right || cy+dy < top || cy+dy >= bottom || data[j] < 2) {
              edge = true
            } else if (data[j] === 2 && gray[j] >= threshold) {
              queue[tail++] = j
              data[j] = 3
            }
          }
        }
      }
      if (edge || tail < minArea || tail > maxArea) continue
      count++
      if (points.length === limit && peak <= points[limit-1].peak) continue
      points.push({x:sumX/tail, y:sumY/tail, area_px:tail, peak})
      points.sort((a,b) => b.peak-a.peak)
      if (points.length > limit) points.pop()
    }
  }
  return {threshold, min_area_px:minArea, max_area_px:maxArea, count, limit, points}
}

export function extractFeatures(data, gray, width, roi, queue, area, bounds) {
  const w = bounds.right-bounds.left, h = bounds.bottom-bounds.top
  const left = new Int32Array(h+1).fill(width)
  const right = new Int32Array(h+1)
  const bins = new Uint32Array(256)
  let sum = 0, squares = 0, contrast = 0, pairs = 0

  // Compare intensities two pixels back from either side of an exposed edge.
  // Reject samples crossing a different region, crossing the ROI or re-entering.
  function sample(i, step, inside, outside) {
    if (inside < 2 || outside < 3 || data[i+step] !== 0 ||
        data[i+2*step] !== 0 || data[i+3*step] !== 0 ||
        data[i-step] !== 2 || data[i-2*step] !== 2) return
    contrast += Math.abs(gray[i-2*step]-gray[i+3*step])
    pairs++
  }
  for (let k = 0; k < area; k++) {
    const i = queue[k], x = i%width, y = Math.floor(i/width)
    const level = gray[i]
    bins[level]++
    sum += level
    squares += level*level
    const row = y-bounds.top
    left[row] = Math.min(left[row],x)
    left[row+1] = Math.min(left[row+1],x)
    right[row] = Math.max(right[row],x+1)
    right[row+1] = Math.max(right[row+1],x+1)
    const lx = x-roi.x, ly = y-roi.y
    sample(i, -1, roi.w-1-lx, lx)
    sample(i, 1, lx, roi.w-1-lx)
    sample(i, -width, roi.h-1-ly, ly)
    sample(i, width, ly, roi.h-1-ly)
  }
  const mean = sum / area
  const sd = Math.sqrt(Math.max(0, squares / area - mean*mean))
  const histogram = Array(32).fill(0)
  let lower = null, upper = null, cumulative = 0
  bins.forEach((n, level) => {
    histogram[level >> 3] += n
    cumulative += n
    if (lower === null && cumulative*2 >= area) lower = level
    if (upper === null && cumulative*2 > area) upper = level
  })
  const threshold = Math.max(180, Math.ceil(mean + 2.5*sd))
  return {
    height_width_ratio:h/w, solidity:area/hullArea(left, right),
    gray:{mean, sd, median:(lower + upper)/2, histogram},
    edge:{mean_abs_difference:pairs ? contrast / pairs : null, samples:pairs},
    bright:area >= 100 && w >= 5 && h >= 5
      ? brightGroups(data,gray,width,bounds,queue,threshold) : null,
  }
}
