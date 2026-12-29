import {reportOwner} from './mdt.js'

export const exampleSeries = [
  '甲状腺超声报告\n病例号 DEMO7　检查日期 2026-03-04\n甲状腺右叶上极实性低回声结节，大小约 1.2×0.8×0.6 cm。',
  '临床记录\n病例号 DEMO7　取材日期 2026-03-11\n右叶上极结节穿刺取材，标本号 Q7。',
  '超声报告\n病例号 DEMO7　检查日期 2024-03-15\n甲状腺右叶上极低回声结节，约 8×6×5 mm。',
  '病理报告\n病例号 DEMO7　接收日期 2026-03-12\n标本号 Q7，甲状腺右叶穿刺标本。镜下所见待补充。',
  '超声报告\n病例号 DEMO7　检查日期 2025-03-07\n甲状腺右叶上极低回声结节，约 10×7×5 mm。'
]

export function documentOf(text,name,role='',ocr=false) {
  return {name,text,ocr,role:role || reportOwner(text) ||
    (/甲状腺/.test(text) && /超声|回声|声像|彩超/.test(text)?'ultrasound':'')}
}

export function selectionOf(groups) {
  return Object.fromEntries(groups.flatMap((keys,i)=>keys.map(key=>[key,String(i+1)])))
}

export function tracksOf(selection) {
  const tracks=new Map()
  for (const [key,group] of Object.entries(selection)) {
    if (!group) continue
    if (!tracks.has(group)) tracks.set(group,[])
    tracks.get(group).push(key)
  }
  return [...tracks.entries()].sort(([a],[b])=>Number(a)-Number(b)).map(([,keys])=>keys)
}

export function wantsDifferences(question) {
  return !/只(?:整理|汇总|看|列|核对|提取)|(?:无需|不用|不必|不要|别|不)(?:再|做|进行|计算)?(?:对比|比对|比较|作差|计算|差值|配对)/.test(question.replace(/\s/g,''))
}
