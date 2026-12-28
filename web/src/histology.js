import {packPreview} from './vision.js'

const size=224

export const isBlock=file=>/\.tiff?$/i.test(file.name)

export function blockMode(choice) {
  if (!choice || (choice.confirmed && choice.qualityOnly)) return ''
  if (choice.confirmed) return 'fields'
  return choice.separate && choice.qualityOnly ? 'quality' : ''
}

// The same central window is used for every block. This checks display range,
// never the stain, tissue type or the association with a specific lesion.
export function blockQuality({tiles,width,height}) {
  if (!Array.isArray(tiles) || tiles.length<2 || tiles.length>16 ||
      new Set(tiles.map(t=>t.rgb)).size!==tiles.length)
    throw new Error('请提供 2 至 16 个不同的病理图块。')
  const rows=tiles.map(({rgb,width:w,height:h},i)=>{
    const data=atob(rgb)
    if (data.length!==size*size*3 || w!==width || h!==height)
      throw new Error('图块尺寸或中心视野数据不一致。')
    let low=255,high=0,white=0,black=0
    for (let j=0;j<data.length;j+=3) {
      const y=Math.round(.299*data.charCodeAt(j)+.587*data.charCodeAt(j+1)+.114*data.charCodeAt(j+2))
      low=Math.min(low,y)
      high=Math.max(high,y)
      if (y>=245) white++
      if (y<=10) black++
    }
    const pct=n=>(100*n/(size*size)).toFixed(1)+'%'
    return '图块 '+(i+1)+' · 亮度 '+low+'–'+high+'，近白 '+pct(white)+'，近黑 '+pct(black)+
      (low===high?'，亮度恒定，请核对原图':'')
  })
  return ['染色未确认，仅检查图块显示范围，未运行 H&E 相似视野检索。',
    tiles.length+' 个独立图块，每块 '+width+' × '+height+' px。仅取首帧中心 224 × 224 px，不能替代病理报告。',
    ...rows].join('\n')
}

// One file is one field. Do not count scanner label images or pyramid levels.
export async function stageBlocks(files,signal,progress=()=>{}) {
  const blocks=files.filter(isBlock).sort((a,b)=>a.name.localeCompare(b.name,'en',{numeric:true}))
  if (!blocks.length) return null
  if (blocks.length<2 || blocks.length>16) throw new Error('请选择同一病例的 2 至 16 个 TIFF 图块。单份大切片请走 MDT 会诊的病理科入口。')
  const photos=files.filter(f=>/\.(png|jpe?g)$/i.test(f.name))
  if (photos.length>1) throw new Error('病理图块每次仅可配一张图片，请分病例添加。')
  const prefixes=blocks.map(file=>file.name.match(/^(\d+)_\d+\.tiff?$/i)?.[1]).filter(Boolean)
  const photoId=photos[0]?.name.match(/^(\d+)\./)?.[1]
  if (new Set(blocks.map(f=>f.name.toLowerCase())).size!==blocks.length ||
      new Set([...prefixes,...(photoId?[photoId]:[])]).size>1)
    throw new Error('发现重名文件或不同病例编号。请只选一个病例目录内的资料。')
  const tiles=[]
  for (const file of blocks) {
    if (!file.size || file.size>12*1024*1024) throw new Error('单个 TIFF 图块须非空且不超过 12 MiB。')
    signal.throwIfAborted()
    progress('读取病理图块 '+(tiles.length+1)+' / '+blocks.length)
    const response=await fetch('/assistant/pathology-block',{method:'POST',mode:'same-origin',
      redirect:'error',headers:{'X-Med-Evidence':'local','Content-Type':'application/octet-stream'},
      body:file,signal})
    if (response.status===404) throw new Error('当前服务尚未加载图块入口，请重启本机工作台。')
    const tile=await response.json()
    if (!response.ok) throw new Error(tile.detail || '病理图块读取失败。')
    if (tiles.some(t=>t.width!==tile.width || t.height!==tile.height))
      throw new Error('请使用同一规格的图块，不要混合不同尺寸。')
    if (tiles.some(t=>t.rgb===tile.rgb)) throw new Error('存在重复的中心视野，请去掉重复图块再试。')
    tiles.push(tile)
  }
  const {width,height}=tiles[0]
  return {role:'pathology',blocks:{width,height,tiles,anchor:0,separate:true,confirmed:false},
    file:{name:tiles.length+' 个 TIFF 图块'},detail:'病理科 · '+width+' × '+height+' px'}
}

export function fields(width,height) {
  const offsets=length=>{
    const n=Math.min(4,Math.floor(length/size))
    return Array.from({length:n},(_,i)=>Math.floor((2*i+1)*length/(2*n))-size/2)
  }
  return offsets(height).flatMap(y=>offsets(width).map(x=>({x,y})))
}

export function histologyIntent(task) {
  return /病理|H\s*&\s*E|组织切片/i.test(task) && /相似|特征检索|相近视野|视野对照/.test(task)
    && !/不做|不要|不必|不用|无需|取消|是什么|指南|文献/.test(task)
}

export function packFields(photo,choice) {
  const {width,height}=photo.image
  const boxes=fields(width,height)
  if (photo.roi || photo.study || !choice?.confirmed || boxes.length<2 || !boxes[choice.anchor] ||
      choice.width!==width || choice.height!==height)
    throw new Error('请核对 H&E 原图并重新选择参考视野。')
  const canvas=document.createElement('canvas')
  canvas.width=canvas.height=size
  const ctx=canvas.getContext('2d',{alpha:false,willReadFrequently:true})
  const tiles=boxes.map(({x,y})=>{
    ctx.fillStyle='white'
    ctx.fillRect(0,0,size,size)
    ctx.drawImage(photo.image,x,y,size,size,0,0,size,size)
    return packPreview(canvas).rgb
  })
  return {confirmed_he:true,width,height,anchor:choice.anchor,tiles}
}
