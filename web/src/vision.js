export function previewSize(w, h) {
  const ratio = Math.min(1, 672 / Math.max(w,h))
  return [Math.max(1, Math.round(w*ratio)), Math.max(1, Math.round(h*ratio))]
}

// The displayed preview and the payload share exactly the same RGB samples.
export function drawPreview(canvas, image, region, pixels) {
  const [w,h] = previewSize(region.w, region.h)
  canvas.width = w
  canvas.height = h
  const ctx = canvas.getContext('2d', {alpha:false})
  ctx.imageSmoothingQuality = 'high'
  ctx.drawImage(image,region.x,region.y,region.w,region.h,0,0,w,h)
  if (!pixels) return
  const frame = ctx.getImageData(0,0,w,h)
  const mask = new Uint8Array(w*h)
  for (let y=0; y<h; y++) {
    const row = (region.y + Math.floor((y+0.5)*region.h/h))*image.width
    for (let x=0; x<w; x++) {
      mask[y*w+x] = pixels[row + region.x + Math.floor((x+0.5)*region.w/w)]
    }
  }
  for (let i=0; i<mask.length; i++) {
    if (!mask[i]) continue
    if (i%w && (i+1)%w && mask[i-1] && mask[i+1] && mask[i-w] && mask[i+w]) continue
    frame.data.set([0,245,215,255],i*4)
  }
  ctx.putImageData(frame,0,0)
}

export function packPreview(canvas) {
  const {width,height} = canvas
  const rgba = canvas.getContext('2d').getImageData(0,0,width,height).data
  const bytes = new Uint8Array(width*height*3)
  for (let i=0,j=0; i<rgba.length; i+=4) {
    bytes[j++] = rgba[i]
    bytes[j++] = rgba[i+1]
    bytes[j++] = rgba[i+2]
  }
  let raw = ''
  for (let i=0; i<bytes.length; i+=16384) raw += String.fromCharCode(...bytes.subarray(i,i+16384))
  return {width,height,rgb:btoa(raw)}
}

export function recentTurns(turns) {
  return turns.slice(-3).map(({question,answer}) => ({
    question,answer:Array.from(answer).slice(0,500).join(''),
  }))
}
