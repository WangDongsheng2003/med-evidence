import {request} from './client.js'

const root = '/assistant/studies'

export async function uploadStudy(files,signal) {
  const nifti = files.some(file=>/\.nii(\.gz)?$/i.test(file.name))
  if (nifti && files.length!==1) throw new Error('NIfTI 每次只能选择一份。')
  if (files.length>512 || files.reduce((sum,f)=>sum+f.size,0)>128*1024*1024)
    throw new Error('最多 512 份文件，总大小不超过 128 MiB。')
  const body = new Blob(files.flatMap(file=>{
    const header = new DataView(new ArrayBuffer(4))
    header.setUint32(0,file.size,true)
    return [header,file]
  }),{type:'application/octet-stream'})
  const response = await fetch(root+'?nifti='+nifti,{method:'POST',body,signal,
    mode:'same-origin',redirect:'error',headers:{'X-Med-Evidence':'local'}})
  const data = await response.json()
  if (!response.ok) throw new Error(typeof data.detail==='string' ? data.detail : '请检查影像格式和大小。')
  return {...data,...defaults(data.series,0)}
}

export function defaults(series,id) {
  const row=series[id]
  return {id,index:Math.floor(row.count/2),width:row.width_window,center:row.center}
}

export function closeStudy(token) {
  if (token) request(root+'/close',{token},'POST').catch(()=>{})
}

export async function frames(study,tool,signal) {
  const {token,id,index,width,center}=study
  const result = await request(root+'/render',{token,series:id,index,tool,
    center:Number(center),width:Number(width)},'POST',signal)
  return result.images.map(row=>({index:row.index,src:'data:image/png;base64,'+row.png}))
}

export function seriesInfo(row) {
  return row.modality+' · '+row.width+' × '+row.height+' · '+row.count+' 层'
}

export function quality(row) {
  const spacing = row.spacing.map(n=>n==null?'未知':Number(n.toPrecision(5))).join(' × ')
  return ['行距 × 列距 × 层距（mm）　'+spacing,...(row.warnings.length ? row.warnings :
    ['基础检查未发现明显异常，仍需人工核对。'])].join('\n')
}

export function requestedIndex(q,study) {
  const match = q.match(/第\s*(\d+)\s*(?:张|层|帧|幅|个切片)/)
  const index = match ? Number(match[1])-1 : study.index
  if (index<0 || index>=study.series[study.id].count) throw new Error('层号超出当前序列范围。')
  return index
}

export function studyActions(study,question,signal) {
  const row = study.series[study.id]
  return {
    inspect:()=>({message:'已载入 '+study.series.length+' 个序列。'}),
    series:()=>({message:'序列 '+(study.id+1)+' · '+seriesInfo(row)+' · '+row.order}),
    quality:()=>({message:seriesInfo(row)+' · '+row.order+'\n'+quality(row)}),
    slice:async()=>{
      const index = requestedIndex(question,study)
      return {message:'第 '+(index+1)+' 层',images:await frames({...study,index},'slice',signal)}
    },
    montage:async()=>({message:'沿存储层序等距取样',images:await frames(study,'montage',signal)}),
  }
}
