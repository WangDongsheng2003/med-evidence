export const guideline = {
  edition: 'C-TIRADS 2020',
  doi: '10.3760/cma.j.cn131148-20210205-00092',
  url: 'https://cmab.yiigle.com/uploads/guide_html/2020甲状腺结节超声恶性危险分层中国指南：C-TIRADS%20-%20中华超声影像学杂志.html',
}

export const fields = [
  ['solid', '完全实性', '实性为主但含囊性成分，选「否」。'],
  ['dark', '极低回声', '需低于颈前带状肌，普通低回声不计分。'],
  ['vertical', '垂直位', '需结合切面与皮肤方向，不能直接用图像高宽比。'],
  ['margin', '边缘模糊、不规则或甲状腺外侵犯', '任一项成立即选「是」，多项同时出现只计一次。'],
  ['micro', '微钙化', '橙圈只标记亮区，不能用亮点数量确认微钙化。'],
  ['comet', '彗星尾伪像', '与微钙化并存时只计微钙化。'],
]

export const example = {
  scope: 'ordinary', solid: 'yes', dark: 'no', vertical: 'no', margin: 'no',
  micro: 'yes', comet: 'yes',
}

const categories = new Map([[-1,'2'], [0,'3'], [1,'4A'], [2,'4B'], [3,'4C'], [4,'4C'], [5,'5']])

export function countFeatures(input) {
  if (input.scope !== 'ordinary') return null
  if (fields.some(([key]) => !['yes', 'no'].includes(input[key]))) return null

  const items = fields.map(([key, label]) => {
    const present = input[key] === 'yes'
    const suppressed = key === 'comet' && present && input.micro === 'yes'
    const points = !present || suppressed ? 0 : key === 'comet' ? -1 : 1
    return { key, label, present, points, suppressed }
  })
  const total = items.reduce((sum, item) => sum + item.points, 0)
  return { items, total, category: categories.get(total) }
}

export const references = [
  { page: 8, label: '计数法', terms: ['计数法', '减去1'] },
  { page: 9, label: '强回声优先级', terms: ['彗星尾伪像只有在', '微钙化'] },
  { page: 10, label: '特殊情形', terms: ['海绵状', '囊性'] },
]

export function matchPassage(chunks, reference) {
  return chunks.find(chunk => {
    const text = chunk.text.replace(/\s/g, '')
    return reference.terms.every(term => text.includes(term))
  })?.evidence_id
}
