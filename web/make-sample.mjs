// Deterministic single-channel test input, not an anatomical segmentation.
import { crc32, deflateSync } from 'node:zlib'
import { mkdirSync, writeFileSync } from 'node:fs'

function number(n) {
  const b = Buffer.alloc(4)
  b.writeUInt32BE(n)
  return b
}

function chunk(type, data) {
  const payload = Buffer.concat([Buffer.from(type), data])
  return Buffer.concat([number(data.length), payload, number(crc32(payload))])
}

const side = 256
const bytes = Buffer.alloc(side * (side + 1))
for (let y = 0; y < side; y++) {
  for (let x = 0; x < side; x++) {
    const u = (0.91 * (x - 128) - 0.415 * (y - 128)) / 85
    const v = (0.415 * (x - 128) + 0.91 * (y - 128)) / 57
    const t = Math.atan2(v, u)
    const r =
      1 +
      0.09 * Math.cos(3 * t + 0.8) +
      0.05 * Math.sin(5 * t - 0.7) +
      0.018 * Math.cos(9 * t) +
      0.01 * Math.sin(13 * t)
    if (Math.hypot(u, v) < r) bytes[y * (side + 1) + 1 + x] = 255
  }
}
const header = Buffer.concat([number(side), number(side), Buffer.from([8, 0, 0, 0, 0])])
mkdirSync(new URL('./public/', import.meta.url), { recursive: true })
writeFileSync(
  new URL('./public/sample-mask.png', import.meta.url),
  Buffer.concat([
    Buffer.from([137, 80, 78, 71, 13, 10, 26, 10]),
    chunk('IHDR', header),
    chunk('IDAT', deflateSync(bytes)),
    chunk('IEND', Buffer.alloc(0)),
  ]),
)
