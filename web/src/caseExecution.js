// A new task, restored archive or changed selection creates a new owner in Assistant.
// Only completed text and compact previews can be reused. Never keep pixel buffers here.
const stores=new WeakMap()
const limit=12

export function caseToolsFor(owner,signal,record=()=>{},refresh=false) {
  if (refresh || !stores.has(owner)) stores.set(owner,[])
  const entries=stores.get(owner)
  return async function call(file,tool,params,run) {
    signal.throwIfAborted()
    const started=performance.now()
    const key=JSON.stringify([tool,params])
    const hit=file && entries.find(e=>e.file===file && e.key===key &&
      (e.done || e.signal===signal))
    let entry=hit
    let state=hit?(hit.done?'复用':'合并请求'):'完成'
    if (!entry) {
      entry={file,key,signal,done:false,promise:Promise.resolve().then(()=>{
        signal.throwIfAborted()
        return run()
      })}
      if (file) {
        entries.push(entry)
        if (entries.length>limit) entries.shift()
      }
    }
    try {
      const result=await entry.promise
      signal.throwIfAborted()
      entry.done=true
      entry.signal=null
      return result
    } catch (err) {
      const index=entries.indexOf(entry)
      if (index!==-1) entries.splice(index,1)
      state=signal.aborted?'已停止':'失败'
      throw err
    } finally {
      record({label:tool,state,ms:performance.now()-started})
    }
  }
}

export function imageOptions(photo,role) {
  const {x,y,w,h}=photo.region || {}
  return [role,x,y,w,h,photo.study?.index,...(photo.scale?[photo.scale,photo.calibration]:[])]
}

export function duration(ms) {
  if (ms>=1000) return (ms/1000).toFixed(2)+' 秒'
  return ms<0.01?'不足 0.01 毫秒':ms.toFixed(2)+' 毫秒'
}
