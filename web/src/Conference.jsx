import {useEffect,useRef,useState} from 'react'
import {Download,Paperclip,ImagePlus,ArrowRight,ClipboardCheck,FilePlus2,Network} from 'lucide-react'
import {Modal} from './shared'
import {FieldMatches,FieldPicker,SlidePicker,BlockPicker} from './Histology.jsx'
import {histologyIntent} from './histology.js'
import {departments,specialties,defaultTask,destination,caseTools,auditLines,imagingIntent,radiologyModes} from './mdt'
import {stageMaterial,downloadCasePdf} from './mdt'
import './conference.css'
import {CaseMemory} from './CaseMemory.jsx'
import {duration} from './caseExecution.js'
import {ScanImport} from './ScanImport.jsx'
import {blockMode} from './histology.js'

const hints={
  radiology:'CT、MR 或 X 线所见，部位与检查日期',
  clinical:'主诉、病史、化验结果与检查时间',
  ultrasound:'超声所见、部位或既往测量',
  pathology:'标本部位、取材方式与报告原文'
}

const names={cxr:'正位胸片多标签评分',lung:'肺结节候选检测',anatomy:'CT 解剖结构分割',both:'肺结节检测和解剖结构分割',mri:'MRI 解剖结构分割 · 3 mm'}

const example={
  radiology:'模拟 CT 记录，检查日期 2026-01-05。目标编号 A1，左侧，原始序列未附。',
  clinical:'模拟病史，主诉为颈部不适。标本号 S01，取材日期 2026-01-08。检验记录待补。',
  ultrasound:'模拟甲状腺超声，目标编号 A1，左叶结节约 1.2 × 0.8 cm。',
  pathology:'模拟病理登记，标本号 S02，接收日期 2026-01-09。取材部位为左侧，镜下记录待补。'
}

function Photo({file,remove}) {
  const [src,setSrc]=useState('')
  useEffect(()=>{
    const url=URL.createObjectURL(file)
    setSrc(url)
    return ()=>URL.revokeObjectURL(url)
  },[file])
  return <div className="case-photo">
    {src && <img src={src} alt="待核对的专科图片"/>}
    <button type="button" className="link" onClick={remove}>{file.name} ×</button>
  </div>
}

function CaseFiles({items,setItems,team,pending,setPending,documentsOnly=false,limit=6}) {
  const active=useRef()
  const [error,warn]=useState('')
  useEffect(()=>()=>active.current?.abort(),[])
  async function stage(files) {
    if (!files.length) return
    if (items.length+files.length>limit) return warn('本次最多补充 '+limit+' 份资料。')
    if (documentsOnly && files.some(file=>!/[.](pdf|txt)$/i.test(file.name)))
      return warn('这里只能追加文字版 PDF 或 TXT。更换影像请用「补充会诊」。')
    const controller=active.current=new AbortController()
    warn('')
    const next=[]
    try {
      for (const [i,file] of files.entries()) {
        setPending('正在识别 '+(i+1)+' / '+files.length)
        next.push(await stageMaterial(file,controller.signal))
        controller.signal.throwIfAborted()
      }
      setItems([...items,...next])
    } catch(err) {
      if (!controller.signal.aborted) warn('本批未添加。第 '+(next.length+1)+' 份读取失败，'+err.message)
    } finally {
      if (!controller.signal.aborted) setPending('')
    }
  }
  return <details className="case-supplement case-bundle" open={documentsOnly || items.length>0 || undefined}>
    <summary>{documentsOnly?'上传原文':'批量添加病例资料'}{items.length>0?' · '+items.length+' 份':''}</summary>
    <small>{documentsOnly?'限文字版 PDF 或 TXT，每份不超过 6 MiB。请核对文字和科室。':
      '仅选同一病例的脱敏资料，最多 6 份 PDF、TXT、PNG 或 JPG。按文字线索或本机影像识别结果分派，请核对归属。补充图片仅做画面观察，专用测量请用下方科室工具。'}</small>
    <input type="file" accept={documentsOnly?'.txt,.pdf':'.txt,.pdf,.jpg,.jpeg,.png'} multiple disabled={!!pending || items.length>=limit} aria-label="批量选择病例资料"
      onChange={e=>{stage(Array.from(e.target.files));e.target.value=''}}/>
    {pending && <div role="status">{pending}　<button type="button" className="link"
      onClick={()=>{active.current?.abort();setPending('')}}>取消读取</button></div>}
    {error && <small role="alert" className="assistant-error">{error}</small>}
    {items.map((item,i)=><div className="case-material" key={i}>
      <div><b>{i+1}. {item.file.name}</b><small>{item.detail} · {item.suggestion?'建议'+departments[item.suggestion]:'归属待确认'}</small></div>
      <select aria-label={'资料 '+(i+1)+' 归属'} value={item.role} disabled={!!pending}
        onChange={e=>setItems(items.map((v,n)=>n===i?{...item,role:e.target.value}:v))}>
        <option value="">选择科室</option>
        {specialties.filter(k=>item.text || k!=='clinical').map(k=><option key={k} value={k}>{departments[k]}</option>)}
      </select>
      <button type="button" className="link" disabled={!!pending} onClick={()=>setItems(items.filter((_,n)=>i!==n))}>移除</button>
      {item.text && <details className="case-original"><summary>核对原文</summary><div className="memory-text">{item.text}</div></details>}
      {item.role && !team.includes(item.role) && <small>请勾选对应科室或移除资料。</small>}
    </div>)}
  </details>
}

export function SupplementForm({data,initial,close,start,suggestion,labels}) {
  const [entries,setEntries]=useState(initial || [])
  const [confirmed,confirm]=useState(false)
  const [pending,setPending]=useState('')
  const [role,select]=useState(suggestion?.role || '')
  const [text,write]=useState('')
  const {number,revision}=data.case
  const candidates=data.assessment.binding_options || []
  const [choices,setChoices]=useState({})
  const bindings=candidates.flatMap(({image,region},i)=>choices[i]?[{image,region,target:choices[i]}]:[])
  const duplicate=bindings.some((b,i)=>bindings.some((a,j)=>j<i && a.image===b.image && a.target===b.target))
  const limit=6-new Set(data.evidence.map(row=>row.item).filter(Boolean)).size
  const ready=!duplicate && confirmed && !pending && !text.trim() && (entries.length>0 || (!labels && bindings.length>0)) && entries.length<=limit &&
    entries.every(row=>row.role && row.text?.trim())
  function update(items) {
    confirm(false)
    setEntries(items)
  }
  function paste() {
    const value=text.trim()
    const file=new File([value],departments[role]+'原文.txt',{type:'text/plain'})
    update([...entries,{file,text:value,role,detail:value.length+' 字',suggestion:role}])
    write('')
    select('')
  }
  return <Modal title="追加原文复核" close={close}>
    <form className="case-form case-append" onSubmit={e=>{e.preventDefault(); if(ready) start(entries,bindings)}}>
      <div className="case-revision">{number} · 第 {revision} 版 → 第 {revision+1} 版</div>
      {labels && <b>{labels.join(' → ')}</b>}
      <p className="small">沿用已有读数，重新核对原文。更换资料或重新测量请用「补充会诊」。</p>
      {candidates.length>0 && <section className="case-guidance">
        <b>核对影像与报告目标</b>
        <p>请对照原图和原文选择。无法确定时留空，下一版仅保留本次确认的对应关系。</p>
        {candidates.map(({label,image,region,targets,reading},i)=><div key={image+':'+region} className="target-match">
          {data.localFigures?.[image] && !candidates.slice(0,i).some(r=>r.image===image) &&
            <img alt={image+' 区域预览'} src={'data:image/png;base64,'+data.localFigures[image]}/>}
          {reading && <div>{reading}</div>}
          <label>{label} [{image}]
            <select aria-label={label+' '+image+' 对应目标'} value={choices[i] || ''}
              onChange={event=>{confirm(false);setChoices({...choices,[i]:event.target.value})}}>
              <option value="">暂不关联</option>
              {targets.map(t=><option key={t.target} value={t.target}>{t.label} [{t.ref}]</option>)}
            </select>
          </label>
          {targets.filter(t=>t.target===choices[i] && t.quote).map(t=>
            <p key={t.target}>报告原句 [{t.ref}]　{t.day}　{t.quote}</p>)}
          <details><summary>核对读数和原文</summary>
            <SourceList ids={[...new Set([image,...targets.flatMap(t=>t.refs || [t.ref])])]} evidence={data.evidence}/>
          </details>
        </div>)}
        {duplicate && <p role="alert">同一图像中的多个区域不能重复关联一个目标，请核对或留空。</p>}
      </section>}
      {suggestion?.role && <div className="case-guidance"><b>优先核对{departments[suggestion.role]}</b>
        <div>{suggestion.text}</div><small>科室已预选，请以原件为准。没有对应资料时可以取消。</small>
      </div>}
      {!suggestion && !!data.assessment.needed?.length && <div className="case-guidance">
        {data.assessment.needed.map(item=><div key={item.role}><b>{departments[item.role]}</b>　{item.text}</div>)}
      </div>}
      <CaseFiles items={entries} setItems={update} team={specialties} pending={pending} setPending={setPending}
        documentsOnly limit={limit-(text.trim()?1:0)}/>
      {entries.length<limit && <details className="case-supplement" open={suggestion?.role ? true : undefined}>
        <summary>或粘贴脱敏原文</summary>
        <textarea aria-label="粘贴原文" value={text} rows={3} maxLength={24000} disabled={!!pending}
          placeholder="只粘贴原始记录，没有编号时请留缺，不要自行填写。" onChange={e=>{write(e.target.value);confirm(false)}}/>
        <div className="row">
          <select aria-label="原文所属科室" value={role} onChange={e=>select(e.target.value)}>
            <option value="">选择科室</option>
            {specialties.map(k=><option key={k} value={k}>{departments[k]}</option>)}
          </select>
          <button className="link" type="button" disabled={!!pending || !role || !text.trim()} onClick={paste}>加入本次复核</button>
        </div>
      </details>}
      <label className="case-attest"><input type="checkbox" checked={confirmed} disabled={!!pending || !(entries.length || bindings.length)}
        onChange={e=>confirm(e.target.checked)}/>已核实原文属于本例并完成脱敏{bindings.length>0?'，已对照原图确认所选目标':''}，同意保留上版记录进行复核</label>
      <div className="row"><small>已选 {entries.length} / {limit} 份</small>
        <button className="primary" disabled={!ready}>确认复核</button></div>
    </form>
  </Modal>
}

export function CaseForm({attachment,kind,cache,question,previous,close,start}) {
  const [task,setTask] = useState(question || previous?.question || defaultTask)
  const [referenceQuery,setQuery]=useState(previous?.referenceQuery || '')
  const [notes,setNotes] = useState(previous?.notes || {})
  const [bundle,setBundle]=useState(previous?.bundle || [])
  const [pending,setPending]=useState('')
  const previousCase=previous?.previousCase
  const [files,setFiles] = useState(previous?.files || {})
  const [photos,setPhotos] = useState(previous?.photos || {})
  const [thyroidMeasure,setMeasure] = useState(false)
  const [team,setTeam] = useState(previous?.team || [...specialties,'qc'])
  const [automatic,setAutomatic] = useState(previous?.automatic ?? true)
  const modes=radiologyModes(attachment,kind)
  const requested=imagingIntent(task,modes)
  const [role,setRole] = useState(requested?'radiology':previous?.role ??
    (kind==='image' && histologyIntent(task)?'pathology':destination(kind,cache.route?.axes?.modality?.code)))
  const [histology,setHistology] = useState(null)
  const [whole,setWhole]=useState(previous?.blocks?{...previous.blocks,confirmed:false,qualityOnly:false}:null)
  const [prior,setPrior]=useState(null)
  const [previousText,setPreviousText]=useState(previous?.previousText || '')
  const [priors,setPriors]=useState(previous?.priorReports || {})
  const priorReports=Object.fromEntries(Object.entries(priors).filter(([k,s])=>team.includes(k) && s.trim()))
  const missingReport=k=>priorReports[k] && !(notes[k]?.trim() || files[k] || bundle.some(f=>f.role===k && f.text)
    || (role===k && attachment && !attachment.image))
  const pathFile=photos.pathology || (role==='pathology' && kind==='image' && !attachment?.roi && attachment?.file)
  const [manual,setManual] = useState(question ? undefined : previous?.mode)
  const [resolution,setResolution] = useState(previous?.resolution || 6)
  const [allowCoarser,allowRetry] = useState(false)
  const [confirmed,confirm] = useState(false)
  const mode=role==='radiology' ? (manual ?? requested) : ''
  const comparable=['cxr','anatomy','mri'].includes(mode)
  const pair=comparable && prior?.mode===mode?prior:null
  const hasData = id=>!!(notes[id]?.trim() || files[id] || photos[id] || bundle.some(f=>f.role===id) ||
    (role===id && attachment) || (id==='pathology' && blockMode(whole)))
  const hasSource = team.some(hasData)
  const attending = team.filter(k=>k==='qc' || !automatic || hasData(k))
  const available = specialties.filter(k=>!attachment?.image || k!=='clinical')
  const tools = caseTools(attachment,role,cache)
  const main = tools.includes('read') ? '提取文字' : tools.includes('box_measure') ?
    (cache.box_measure?'复用框选测量':'执行框选分割与测量') : tools.includes('measure') ? '复用超声测量' :
      tools.includes('quality') ? '检查序列质量并读取当前切片' : '由本机视觉模型描述预览图'
  const duplicate=role && (attachment?.image ? photos[role] : attachment && files[role])
  const needsField=histologyIntent(task) && !histology && !whole?.confirmed
  const missingCurrent=team.includes('clinical') && previousText.trim() && !hasData('clinical')
  const ready = task.trim() && hasSource && !duplicate && !needsField && team.length>=2 && (!role || team.includes(role)) && (!mode || confirmed)
    && (!whole || blockMode(whole)) && (!pair || pair.confirmed) && !missingCurrent && !team.some(missingReport)
    && !pending && (!previous?.reattached || role) && referenceQuery.trim().length!==1 && bundle.every(f=>f.role && team.includes(f.role))
  const canMeasure=photos.ultrasound || (role==='ultrasound' && attachment?.image && !attachment.study && !attachment.roi)
  function toggle(id) {
    if (id==='ultrasound') setMeasure(false)
    if (id==='pathology') {setHistology(null);setWhole(null)}
    if (team.includes(id)) setTeam(team.filter(k=>k!==id))
    else setTeam([...team,id])
  }
  function assign(id) {
    setPrior(null)
    if (id==='pathology' && attachment?.image) setWhole(null)
    allowRetry(false)
    confirm(false)
    setMeasure(false)
    setHistology(null)
    setRole(id)
    if (id && !team.includes(id)) toggle(id)
  }
  return <Modal title="MDT 多科会诊" close={close}>
    <form className="case-form" onSubmit={e=>{
      e.preventDefault()
      if (ready) start({team,automatic,notes,files,photos,role,question:task.trim(),mode,resolution,confirmed,histology,bundle,previousCase,referenceQuery,priorReports,
        whole,blocks:whole?.separate?whole:null,previousFiles:pair?.files,paired:pair?.confirmed,previousText:team.includes('clinical')?previousText:'',
        allowCoarser:!pair && allowCoarser && resolution===3 && ['anatomy','both'].includes(mode),
        thyroidMeasure:!!canMeasure && team.includes('ultrasound') && thyroidMeasure})
    }}>
      {previousCase && <div className="case-revision">{previousCase.number} · 将生成第 {previousCase.revision+1} 版。更换病例请点「新任务」。</div>}
      {previous?.reattached ? <p className="case-followup">请核对这次影像与存档文字属于同一病例，并确认附件归属和本次工具。</p> :
        previous?.needsFiles && <p className="case-followup">上次的原始影像或读取失败的资料未恢复。需要重新分析时请补充原件。</p>}
      <p className="small">请提供同一病例的脱敏资料。各科在本机独立提取记录，再交叉核对。
        {!previousCase && !attachment && !specialties.some(hasData) && <button type="button" className="link" onClick={()=>{
          setTeam([...specialties,'qc'])
          setAutomatic(true)
          setTask('模拟会诊，核对目标、标本号和取材时间。')
          setNotes(example)
        }}>填入模拟病例</button>}
      </p>
      <label className="case-title">会诊问题
        <textarea aria-label="会诊问题" rows={2} value={task} maxLength={300} onChange={e=>{
          setTask(e.target.value)
          confirm(false)
          allowRetry(false)
          setHistology(null)
        }} />
      </label>
      {attachment && <div className="case-attachment">
        <div><b>当前附件</b>　{attachment.file.name}</div>
        <select value={role} aria-label="附件归属" onChange={e=>assign(e.target.value)}>
          <option value="">{previous?.reattached?'请选择科室':'不使用当前附件'}</option>
          {available.map(k=><option key={k} value={k}>{departments[k]}</option>)}
        </select>
        {role==='radiology' && modes.length>0 && <>
          <span>放射科工具</span>
          <select aria-label="放射科工具" value={mode} onChange={e=>{setManual(e.target.value);setPrior(null);confirm(false);allowRetry(false)}}>
            <option value="">仅查看预览图</option>
            {modes.map(k=><option key={k} value={k}>{names[k]}</option>)}
          </select>
          {['anatomy','both'].includes(mode) && <>
            <span>分割分辨率</span>
            <select aria-label="分割分辨率" value={resolution} onChange={e=>{setResolution(Number(e.target.value));confirm(false);allowRetry(false)}}>
              <option value="6">6 mm · 快速</option><option value="3">3 mm · 较慢</option>
            </select>
            {resolution===3 && !pair && <label className="rad-confirm"><input type="checkbox" checked={allowCoarser}
              onChange={e=>allowRetry(e.target.checked)}/>若 3 mm 网格过大，允许用 6 mm 重试一次</label>}
          </>}
        </>}
        {mode ? <label className="rad-confirm">
          <input type="checkbox" checked={confirmed} onChange={e=>confirm(e.target.checked)}/>
          {mode==='cxr'?'确认是完整的正位胸片，使用全图预览评分。':
            mode==='mri'?'确认是同一序列的三维 MRI，采用 3 mm 网格分割。':
            '确认是'+(mode==='anatomy'?'三维 CT':'胸部三维 CT')+'，灰度为 HU。将处理整个序列，可能需要数分钟。'}
        </label> : <small>{role ? (role==='pathology' && attachment.image && histology?'检索相似视野':
          role==='ultrasound' && thyroidMeasure && attachment.image?'执行甲状腺超声分割与测量':main)+'。请核对附件归属。' : '如需使用该附件，请选择对应科室。'}</small>}
        {duplicate && <small className="assistant-error">同科有重复附件，请移除其中一份。</small>}
      </div>}
      <div className="row"><b>{automatic?'按资料自动分派':'手动指定科室'}</b>
        <button type="button" className="link" onClick={()=>{
          setMeasure(false);setHistology(null);setAutomatic(!automatic)
          setTeam([...specialties,'qc'])
        }}>{automatic?'手动指定':'自动分派'}</button></div>
      {comparable && <details key={mode} className="case-supplement">
        <summary>对照既往影像（可选）{pair && ' · 已选 '+pair.files.length+' 份'}</summary>
        <small>{mode==='cxr'?'选择一张正位胸片（PNG、JPG 或 DICOM）。':'选择一个同部位的 DICOM 序列或一份 NIfTI。'}仅对照同名标签，不进行图像配准。</small>
        {pair && <small>{pair.files[0].name}{pair.files.length>1?' 等 '+pair.files.length+' 份':''}</small>}
        <input type="file" aria-label="既往影像" multiple={mode!=='cxr'} accept={mode==='cxr'?'.png,.jpg,.jpeg,.dcm':'.dcm,.nii,.nii.gz'}
          onChange={e=>{
            const files=Array.from(e.target.files)
            if (files.length) {setManual(mode);setPrior({mode,files,confirmed:false});allowRetry(false)}
            e.target.value=''
          }}/>
        {pair && <>
          <button type="button" className="link" onClick={()=>setPrior(null)}>移除既往影像</button>
          <label className="case-confirm"><input type="checkbox" checked={pair.confirmed}
            onChange={e=>setPrior({...pair,confirmed:e.target.checked})}/>确认是同一病例的既往检查，部位、模态和采集条件可比，已脱敏</label>
        </>}
      </details>}
      <CaseFiles items={bundle} setItems={setBundle} team={team} pending={pending} setPending={setPending}/>
      <ScanImport disabled={!!pending || bundle.length>=6} accept={text=>setBundle([...bundle,{
        text,file:new File([text],'已核对扫描件.txt',{type:'text/plain'}),role:'',detail:'OCR 转录 · 已人工核对',ocrReviewed:true
      }])}/>
      <div className="case-fields">
        {specialties.map(k=><div key={k} className="case-field">
          <div className="row">
            {automatic?<b>{departments[k]}</b>:<label><input type="checkbox" checked={team.includes(k)} onChange={()=>toggle(k)} disabled={role===k}/>{departments[k]}</label>}
            {team.includes(k) && <div className="case-add">
            {['ultrasound','pathology'].includes(k) && !(attachment?.image && role===k) && !(k==='pathology' && whole) && <label className="case-file">
              <ImagePlus size={14}/>{photos[k]?'换图':'附图'}
              <input type="file" aria-label={departments[k]+'图片'} accept=".png,.jpg,.jpeg"
                onChange={e=>{
                  const photo=e.target.files[0]
                  if (photo) {
                    if (k==='ultrasound') setMeasure(false)
                    if (k==='pathology') setHistology(null)
                    setPhotos({...photos,[k]:photo})
                  }
                  e.target.value=''
                }}/>
            </label>}
            <label className="case-file">
              <Paperclip size={14}/>{files[k]?'更换':'附文档'}
              <input type="file" aria-label={departments[k]+'文档'} accept=".txt,.pdf"
                onChange={e=>{setFiles({...files,[k]:e.target.files[0]});e.target.value=''}}/>
            </label></div>}
          </div>
          {team.includes(k) && <>
            {previous?.followups?.[k]?.map((job,i)=><div className="case-followup" key={i}>
              上次待核　{job.action}
            </div>)}
            {files[k] && <button type="button" className="link" onClick={()=>setFiles({...files,[k]:null})}>{files[k].name} ×</button>}
            {photos[k] && <Photo file={photos[k]} remove={()=>{
              if (k==='ultrasound') setMeasure(false)
              if (k==='pathology') setHistology(null)
              setPhotos({...photos,[k]:null})
            }}/>}
            {k==='ultrasound' && canMeasure && <label className="case-confirm">
              <input type="checkbox" checked={thyroidMeasure} onChange={e=>setMeasure(e.target.checked)}/>
              确认是甲状腺超声，分割并测量最多 5 个候选区域
            </label>}
            {k==='pathology' && pathFile && <FieldPicker file={pathFile} choice={histology} select={setHistology}/>}
            {k==='pathology' && !pathFile && !(role===k && attachment?.image) &&
              (whole?.separate?<BlockPicker choice={whole} select={setWhole}/>:<SlidePicker choice={whole} select={setWhole}/>)}
            {k==='pathology' && role===k && attachment?.image && !pathFile &&
              <small>此附件只看预览。相似视野检索需使用未框选的 PNG 或 JPG。</small>}
            <textarea rows={2} aria-label={departments[k]+'资料'} placeholder={hints[k]} maxLength={2400} value={notes[k]||''}
              onChange={e=>setNotes({...notes,[k]:e.target.value})} />
            {['ultrasound','radiology'].includes(k) && <details className="case-supplement" open={previous?.priorReports?.[k]?true:undefined}>
              <summary>对照既往报告（可选）</summary>
              <small>上方填本次，下方填既往。请核实两期部位、切面和测量方式可比。各摘录一段同一目标的原文，限 200 字。缺失编号请留空，不要补造。</small>
              <textarea rows={2} aria-label={'既往'+departments[k]+'报告'} maxLength={200}
                placeholder="例如 病例号 C01，检查日期 2026-01-02。目标号 A1，甲状腺左叶结节 1.2 × 0.8 cm。"
                value={priors[k]||''} onChange={e=>setPriors({...priors,[k]:e.target.value})}/>
              {missingReport(k) && <small>请在上方补充本次报告文字。</small>}
            </details>}
            {k==='clinical' && <details className="case-supplement" open={previous?.previousText?.trim()?true:undefined}>
              <summary>对照既往检验（可选）</summary>
              <small>请分别注明检验日期和单位，例如「检验日期 2026-01-02，TSH 2.4 mIU/L」。</small>
              <textarea rows={2} aria-label="既往临床记录" maxLength={2400} placeholder="粘贴同一病例的既往检验记录" value={previousText}
                onChange={e=>setPreviousText(e.target.value)}/>
              {missingCurrent && <small>请在上方补充本次临床记录。</small>}
            </details>}
          </>}
        </div>)}
      </div>
      <div className="case-qc"><b>报告质控</b>　始终参加，核对证据、冲突及表述风险</div>
      <details className="case-supplement" open={previous?.referenceQuery?true:undefined}>
        <summary>查阅本地文献（可选）</summary>
        <small>只用以下关键词检索。请勿输入个人信息，留空跳过。</small>
        <input aria-label="文献检索词" value={referenceQuery} maxLength={120}
          placeholder="例如 甲状腺结节 超声测量" onChange={e=>setQuery(e.target.value)}/>
        {referenceQuery.trim().length===1 && <small>请至少输入两个字。</small>}
      </details>
      {needsField && <div className="case-followup">如需检索相似视野，请在病理科添加 H&amp;E 局部图或大切片并勾选确认。仅查看画面时，请修改会诊问题。</div>}
      <p className="small">每科可另附一份文字版 PDF 或 TXT。超声科和病理科还可各附一张 PNG 或 JPG。更换病例请点「新任务」。</p>
      <div className="row"><span className="small">{hasSource?attending.map(k=>departments[k]).join(' · '):'请先添加至少一份资料'}</span>
        <button className="primary" disabled={!ready}>开始会诊</button></div>
    </form>
  </Modal>
}

export function ConferenceProgress({flow,toggle}) {
  const paused=flow.status==='paused'
  const states={done:'已完成',request:'核查中',reply:'已回传',start:'处理中',waiting:'等待中',missing:'缺资料'}
  return <section aria-label="会诊进度" className="case-progress">
    <div className="row"><b>{flow.round?'第 '+flow.round+' 轮':'会诊准备'} · {paused?'已暂停后续步骤':flow.stage}</b>
      <button type="button" className="secondary" onClick={toggle} disabled={!['paused','running'].includes(flow.status)}>
        {paused?'继续会诊':flow.status==='changing'?'正在切换…':'暂停会诊'}
      </button>
    </div>
    <ol className="case-track" aria-label="当前执行阶段">
      {['整理资料','专科分析','交叉核对','文献回查'].slice(0,flow.lookup?4:3).map((label,index)=>
        <li key={label} aria-current={index===(flow.step||0)?'step':undefined} className={index<(flow.step||0)?'done':''}>
          {index<(flow.step||0)?'✓ ':''}{label}</li>)}
    </ol>
    {flow.replans?.map((note,i)=><p key={i}>{note}</p>)}
    {paused && <p>当前调用结束后暂停，10 分钟内可继续。请保留此标签页并保持本机服务运行。</p>}
    {flow.error && <p role="alert">{flow.error}</p>}
    {flow.jobs.map(job=><div key={job.role} className="case-job">
      <b>{departments[job.role]}</b>
      <div>{job.task}{job.tools.length>0 && <small>{job.tools.join(' · ')}</small>}</div>
      <span>{states[flow.roles[job.role]] || (flow.round===3?'无需追加':'待分派')}</span>
    </div>)}
    <details><summary>执行记录 · {flow.log.length} 条</summary>
      <ol>{flow.log.map((step,i)=><li key={i}>{step}</li>)}</ol>
    </details>
  </section>
}

function SourceList({ids,evidence}) {
  return [...new Set(ids)].map(id=>{
    const row=evidence.find(r=>r.id===id)
    return row && <p key={id}>[{id}] {row.tool==='previous'?'既往 · ':''}{row.ocr_reviewed?'OCR 转录 · ':''}{row.text}</p>
  })
}

function CrossReview({data}) {
  if (!data.comparisons?.length) return null
  return <section className="case-pairs" aria-label="跨科核对">
    <b>跨科核对</b>　<small>展开对照原文，字段相同仍需核实病例和目标。</small>
    {data.comparisons.map((item,i)=><details key={i} className={item.status} open={item.status==='conflict'}>
      <summary>{item.title}　<small>{item.roles.map(r=>departments[r]).join(' · ')}</small></summary>
      <div>{item.message}</div>
      <SourceList ids={item.refs} evidence={data.evidence}/>
    </details>)}
  </section>
}

function background(library) {
  const link=library?.link
  if (!link) return ''
  const item=library.items.find(row=>row.id===link.id && !row.stale && row.snippet.includes(link.quote))
  if (!item) return ''
  return (link.ref?'测量方法核对 ['+link.ref+']':'方法核对')+' · 文献背景 ['+link.id+'] '+item.title+' 第 '+item.page+' 页\n'+link.quote
}

function TargetRecords({data}) {
  const index=data.assessment?.targets
  if (!index?.rows?.length) return null
  const entries=[...index.rows].sort((a,b)=>a.role.localeCompare(b.role) ||
    a.target.localeCompare(b.target,'zh',{numeric:true}) || a.day.localeCompare(b.day))
  const changes=index.changes.filter(c=>!data.assessment.answer?.lines.some(a=>a.text===c.text))
  return <details className="target-records">
    <summary>报告目标对照 <small>{entries.length} 条记录 · 点击查看原句</small></summary>
    {index.clipped && <p>记录较多，仅列出部分原文。请分批核对。</p>}
    {changes.map((c,i)=><details key={i}><summary>{c.text}</summary>
      <SourceList ids={c.refs} evidence={data.evidence}/></details>)}
    {entries.map((r,i)=><details key={r.ref+'-'+i} className="target-entry">
      <summary><span>{departments[r.role]}{r.prior?' · 既往':''}</span> {r.label} <small>[{r.ref}]</small></summary>
      <p>{r.quote}</p>
      <SourceList ids={r.refs} evidence={data.evidence}/>
    </details>)}
    <small>报告读数按原单位换算。影像区域须人工确认，记录先后和尺寸相近不能证明是同一目标。</small>
  </details>
}

function Assessment({data,open}) {
  const {assessment,plan}=data
  const excerpt=background(data.literature)
  if (!assessment) return null
  return <section className="case-assessment" aria-label="综合报告">
    {assessment.bindings?.map(item=><details key={item.text}>
      <summary>{item.text}</summary>
      {item.reading && <p>影像工具　{item.reading}</p>}
      {item.quote && <p>报告原句　{item.quote}</p>}
      <SourceList ids={item.refs} evidence={data.evidence}/>
    </details>)}
    {data.case?.supplement && !data.case.supplement.steps && <p className="case-reuse">{data.case.supplement.message}</p>}
    {!!data.case?.link_changes?.length && <section className="case-pairs" aria-label="关联变化">
      <b>关联变化</b>　<small>与第 {data.case.revision-1} 版对照，点击核对本版依据</small>
      {data.case.link_changes.map(row=>row.refs.length?<details key={row.text}><summary>{row.text}</summary>
        <SourceList ids={row.refs} evidence={data.evidence}/></details>:<p key={row.text}>{row.text}</p>)}
    </section>}
    {!!assessment.fusion?.length && <section className="case-pairs case-fusion" aria-label="多模态证据核验">
      <b>多模态证据核验</b>
      {assessment.fusion.map((pair,i)=><details key={pair.roles.join('-')}
        className={pair.status==='unlinked'?'review':pair.status} open={i===0 || pair.status==='conflict'}>
        <summary>{pair.roles.map(k=>departments[k]).join(' ↔ ')}　{pair.label}</summary>
        <div>{pair.reason}{pair.action}</div>
        {pair.limits.map(text=><small key={text}>{text}。</small>)}
        <details><summary>查看 {pair.refs.length} 条依据</summary>
          <SourceList ids={pair.refs} evidence={data.evidence}/>
        </details>
      </details>)}
    </section>}
    {plan.failures?.map((f,i)=><div className="case-followup" key={f.role+f.tool+i}>
      <b>{departments[f.role]} · {f.label}未完成</b>　{f.reason}
    </div>)}
    {(assessment.display_lines || assessment.lines).map((line,i)=>line.refs.length?
      <details key={i}><summary>{line.text}　<small>{line.refs.map(id=>'['+id+']').join(' ')}</small></summary>
        <SourceList ids={line.refs} evidence={data.evidence}/>
      </details>:<p key={i}>{line.text}</p>)}
    {data.literature && <div className="case-next">
      {excerpt?<><b>方法参考 · 请对照原文，不作为本例所见</b>
        <p>{excerpt}</p>
        <button className="link" onClick={()=>open(data.literature.items.find(r=>r.id===data.literature.link.id).evidence_id)}>查看参考原文</button>
      </>:data.literature.scope_hint?<small>{data.literature.scope_hint}</small>:
        <small>{data.literature.invalid_scope?'文献范围已失效':data.literature.unavailable?'本地检索不可用':
        data.literature.items.length?'候选文献需人工核对':'未命中本地文献'}，本次未引入文献摘录。</small>}
    </div>}
    {!!assessment.actions.length && <div className="case-next"><b>后续核对</b>
      {assessment.actions.map(text=><div key={text}>{text}</div>)}
    </div>}
  </section>
}

function CaseIndex({data}) {
  const book=data.case
  if (!book) return null
  const rows=items=>items.map((row,i)=><details key={i}>
    <summary>{row.text}</summary><SourceList ids={row.refs} evidence={data.evidence}/>
  </details>)
  return <section className="case-pairs case-index" aria-label="病例档案">
    <b>{book.number} · 第 {book.revision} 版</b>
    {!!book.supplement?.links.length && <details>
      <summary>沿用的影像记录 · {book.supplement.links.length} 条</summary>
      {book.supplement.links.map(link=><details key={link.ref}>
        <summary>{departments[link.role]} · 第 {book.supplement.revision} 版 {link.previous_ref} → 本版 {link.ref}</summary>
        <SourceList ids={[link.ref]} evidence={data.evidence}/>
      </details>)}
    </details>}
    <details><summary>{book.manifest.length} 项资料与读数 · 病例时间线</summary>
      {book.manifest.map(m=><details key={m.id}><summary>[{m.id}] {departments[m.role]} · {m.label}</summary>
        {data.localFigures?.[m.id+'.1'] && <img alt={m.id+' 预览图'} src={'data:image/png;base64,'+data.localFigures[m.id+'.1']}/>}
        <SourceList ids={data.evidence.filter(r=>r.id.startsWith(m.id+'.')).map(r=>r.id)} evidence={data.evidence}/>
      </details>)}
      {book.timeline.length?<><b>按原文日期排列</b>{rows(book.timeline)}</>:<small>未提取到明确日期。</small>}
      {book.clipped && <small>仅展示前 100 条日期记录。</small>}
    </details>
    {book.changes.length>0 && <div><b>上次分歧复查</b>{rows(book.changes)}</div>}
    {book.tasks.map((task,i)=><details key={i} open={task.tool.startsWith('二次会诊')}>
      <summary>{departments[task.role]} · {task.tool}　{task.cause}</summary>
      {rows(task.rows)}
    </details>)}
  </section>
}

function Performance({data}) {
  const stats=data.performance
  if (!stats) return null
  const audit=stats.reliability
  const local=data.preparation || []
  const groups=new Map()
  for (const entry of stats.events) {
    const key=[departments[entry.role] || '主智能体',entry.label,entry.state].join(' · ')
    const row=groups.get(key) || {times:0,ms:0}
    row.times++
    row.ms+=entry.ms
    groups.set(key,row)
  }
  return <details className="case-performance">
    <summary>执行耗时 · 服务端 {duration(stats.elapsed_ms)} · 模型选择复用 {stats.choice_hits} 次</summary>
    <small>模型选择实际调用 {stats.choice_calls} 次，独立补查并行 {stats.batches} 批。选择次数仅统计从候选项中选取结果的请求，工具调度单列。服务端耗时包含等待，多个步骤可同时进行。</small>
    {[...groups].map(([key,row])=><div key={key}>{key} × {row.times}　{duration(row.ms)}</div>)}
    {audit && <section className="case-trace" aria-label="服务端调用记录">
      <b>服务端调用记录</b>　<small>追踪号 {audit.trace}</small>
      <div>模型请求 {audit.calls}/{audit.max_calls} 次（含调度），累计 {duration(audit.model_ms)} / {audit.max_seconds} 秒。
        只读核对 {audit.reads}/{audit.max_reads} 次，重试共 {audit.retries} 次。</div>
      <ol>{audit.events.map(step=><li key={step.step} className={['ok','empty','skipped'].includes(step.code)?'':'case-exception'}>
        <span>+{duration(step.at_ms)}</span> {departments[step.role] || '主智能体'} · {step.label}　
        {step.code==='ok'?step.action:step.reason+' · '+step.action}
      </li>)}</ol>
    </section>}
    {!!local.length && <><b>本页附件处理</b>
      {local.map((item,i)=><div key={i}>{item.label} · {item.state}　{duration(item.ms)}</div>)}</>}
  </details>
}

function NextCheck({data,append,revise,disabled}) {
  const step=data.assessment?.next_step
  if (!step || step.kind==='verify') return null
  const editable=append && !data.blocked && (step.kind==='append' || step.kind==='bind')
  const action=editable?()=>append(step):revise
  const button=editable ? step.kind==='bind'?'核对目标':'补充'+departments[step.role]+'原文' : '复查资料'
  return <section className={'case-next-step'+(data.blocked?' attention':'')} aria-label="下一步">
    <div><b><ClipboardCheck size={17}/>{data.blocked?'先处理质控问题':'下一步'}</b>
      <div>{step.text}</div></div>
    {action && <button className="secondary" disabled={disabled} onClick={action}>
      {editable?<FilePlus2 size={16}/>:<ArrowRight size={16}/>}{button}</button>}
  </section>
}

function Receipts({data}) {
  const receipts=data.plan?.receipts || []
  if (!receipts.length) return null
  const roles=new Set(receipts.map(r=>r.target))
  const gaps=receipts.filter(r=>r.status!=='returned')
  return <section className="case-receipts" aria-label="科室补查回执">
    <details><summary><Network size={16}/>科室补查
      <small>{roles.size} 科 · {receipts.length} 项回执{gaps.length?' · '+gaps.length+' 项待核':''}</small></summary>
      {receipts.map(row=><div key={row.target+row.tool}>
        <b>{departments[row.target]}</b>
        <div>{row.label}
          {row.refs.length?<details><summary>查看本科依据 · {row.refs.join('、')}</summary>
            <SourceList ids={row.refs} evidence={data.evidence}/></details>:<small>{row.status==='failed'?'未完成':'未找到对应原句'}</small>}
        </div>
      </div>)}
      <small>质控核对了回执来源。是否对应同一目标，仍需对照原件。</small>
    </details>
  </section>
}

export function ConferenceReport({data,revise,disabled,open,relink,append}) {
  const files=useRef()
  const [verified,verify]=useState(false)
  const [images,include]=useState(false)
  const [writing,write]=useState(false)
  const [pdfError,warn]=useState('')
  const hasImages=Object.keys(data.localFigures || {}).length || data.readings?.some(r=>r.preview || r.images?.length)
  async function pdf() {
    if (data.blocked || !verified || writing) return
    write(true)
    warn('')
    try {await downloadCasePdf(data,images)}
    catch (err) {warn(err.message)}
    finally {write(false)}
  }
  function download(){
    if (data.blocked || !verified) return
    const link=document.createElement('a')
    const reference=background(data.literature)
    link.href=URL.createObjectURL(new Blob(['\ufeff',data.report,reference?'\n\n仅作背景参考\n'+reference:'',
      '\n\n会诊记录\n',auditLines(data).join('\n\n')],{type:'text/plain;charset=utf-8'}))
    link.download='MDT会诊研究草稿.txt'
    link.click()
    setTimeout(()=>URL.revokeObjectURL(link.href),1000)
  }
  return <section className="case-result">
    <div className="row"><b>MDT 会诊记录</b><small>{data.roles.length} 个角色 · {data.plan?.rounds?.length ?? 2} 轮 · {data.deliveries.length} 次意见投递
      {!!data.plan?.handoffs?.length && ' · '+data.plan.handoffs.length+' 次定向核查'}</small></div>
    <div className={'case-verdict'+(data.blocked?' blocked':'')}>
      <strong>{data.blocked?'暂停导出':'待人工复核'}</strong>{data.summary}
      {data.performance?.reliability?.disabled && <div>{data.performance.reliability.disabled}，本轮已停止模型请求。
        请检查本机服务或缩小任务后重新会诊。详见「任务规划 → 执行耗时」。</div>}
    </div>
    {data.case?.supplement?.steps && <small className="case-delta">{data.case.supplement.message}</small>}
    {!!data.assessment?.answer?.lines.length && <section className="case-answer" aria-label="本次回答">
      {data.assessment.answer.lines.map((item,i)=>item.refs.length?
        <details key={i}><summary>{item.text} <small>{item.refs.map(id=>'['+id+']').join(' ')}</small></summary>
          <SourceList ids={item.refs} evidence={data.evidence}/>
        </details>:<p key={i}>{item.text}</p>)}
      <small>{data.assessment.answer.via} · 点击编号所在行核对原文</small>
    </section>}
    {!!data.assessment?.limits?.length && <section className="case-scope" aria-label="读数限制">
      {data.assessment.limits.map(item=><details key={item.refs[0]}>
        <summary>{item.text} [{item.refs[0]}]</summary>
        <SourceList ids={item.refs} evidence={data.evidence}/>
      </details>)}
    </section>}
    <TargetRecords data={data}/>
    <NextCheck data={data} append={append} revise={revise} disabled={disabled}/>
    <Receipts data={data}/>
    {data.snapshot && <CaseMemory data={data} open={open} disabled={disabled}>
      {relink && <>
        <input hidden multiple type="file" accept=".png,.jpg,.jpeg,.dcm,.dicom,.nii,.nii.gz,application/dicom"
          aria-label="选择本例影像" ref={files} onChange={e=>{relink(Array.from(e.target.files));e.target.value=''}}/>
        <button className="link" disabled={disabled} onClick={()=>files.current.click()}>为本例补充影像</button>
      </>}
    </CaseMemory>}
    {!!data.assessment?.questions?.length && <section className="case-guidance" aria-label="请确认">
      <details open={data.blocked || undefined}><summary>待确认事项 · {data.assessment.questions.length}</summary>
      {data.assessment.questions.map(item=>item.refs.length?<details key={item.text}>
        <summary>{item.text}</summary><SourceList ids={item.refs} evidence={data.evidence}/>
      </details>:<p key={item.text}>{item.text}</p>)}
      <small>{data.blocked?'核实后请用「补充会诊」更正资料。':'可在「追加原文」中补齐资料，或用「补充会诊」更正。'}</small>
      </details>
    </section>}
    <div className="case-folds">
      <details open={data.blocked || data.case?.supplement?.steps?.includes('report') || undefined} className="case-report-fold">
        <summary>综合报告与依据 <small>{data.assessment?.audit?.checked ?? 0} 条引用核查</small></summary>
        {!!data.assessment?.coverage?.length && <section className="case-scope" aria-label="资料范围">
          <details><summary>资料范围　{data.assessment.coverage.map(item=>item.text).join('　')}</summary>
            {data.assessment.coverage.map(item=><div key={item.text}><b>{item.text}</b>
              <SourceList ids={item.refs} evidence={data.evidence}/></div>)}
          </details>
        </section>}
        <Assessment data={data} open={open}/>
        <CrossReview data={data}/>
        <CaseIndex data={data}/>
        <div className="case-summary">{data.details || data.report}</div>
      </details>
    </div>
    {!!data.plan?.handoffs?.length && <section className="case-requests" aria-label="定向核查">
      <b>定向核查</b>
      {data.plan.handoffs.map(job=><details key={job.target}>
        <summary>{departments[job.sender]} → {departments[job.target]}　{job.task}</summary>
        <div>{departments[job.target]}回执　{job.answer}</div>
        <SourceList ids={job.refs} evidence={data.evidence}/>
      </details>)}
    </section>}
    {data.plan && <section className="case-agenda">
      <details><summary>任务规划 · {data.plan.goal}　<small>{data.plan.via} · 回查 {data.plan.updates.length} 科</small></summary>
        {data.replans?.map((line,i)=><p className="case-followup" key={i}>{line}</p>)}
        {!!data.plan.requested?.length && <div>提问重点　{data.plan.requested.join('、')}</div>}
        <div>{data.plan.automatic?'按资料分派':'手动指定'} · 有资料的科室　{data.plan.dispatch}</div>
        {data.plan.jobs?.map(job=><div key={job.role}>
          <b>{departments[job.role]}</b>　{job.task}
          {!!job.tools.length && <small> · {job.tools.join('、')}</small>}
        </div>)}
        {data.plan.rounds?.map((phase,i)=><div key={i}>第 {i+1} 轮 · {phase.title}　{phase.roles.map(k=>departments[k]).join('、')}</div>)}
        {data.plan.retries?.map((line,i)=><div key={i}>{line}</div>)}
        {data.plan.actions?.map((step,i)=><div key={i}>
          <b>{step.via}</b>　{step.label}　<small>{step.state}{step.count?' · '+step.count+' 条':''}</small>
          {step.batch && <small>　并行批次 {step.batch}</small>}
          {step.reused && <small>　复用已解析记录</small>}
          {Number.isFinite(step.ms) && <small>　{duration(step.ms)}</small>}
          {step.arguments?.order && <small>　日期{step.arguments.order}{step.arguments.limit?'，最多 '+step.arguments.limit+' 条':''}</small>}
          {step.arguments?.tests && <small>　项目 {step.arguments.tests}</small>}
          {step.reason && <span>　{step.reason}</span>}
          {!!step.added?.length && <small> → 追加{step.added.join('、')}</small>}
          {step.after && <details>
            <summary>接续「{step.after}」 · {step.refs?.length?'查看补查依据':'查看处理结果'}</summary>
            {step.hint && <p>{step.hint}</p>}
            {!!step.refs?.length && <SourceList ids={step.refs} evidence={data.evidence}/>}
          </details>}
        </div>)}
        {!!data.plan.remaining?.length && <div>缺少前置结果，未执行{data.plan.remaining.join('、')}</div>}
        {data.plan.updates.map(step=><div key={step.role}>
          <b>{departments[step.role]}</b>　{step.reason}
          {step.refs.length ? <SourceList ids={step.refs} evidence={data.evidence}/> : ' · 未找到可补充的原文'}
        </div>)}
        <small>{data.plan.conclusion && data.plan.conclusion+' · '}{data.plan.outcome}</small>
        <Performance data={data}/>
      </details>
    </section>}
    {[[ '病史摘录',data.labs?.history ],['检验记录',data.labs?.lines],['两期记录对照',data.trends]].map(([title,items])=>
      items?.length>0 && <section key={title} className="case-pairs" aria-label={title}>
        <b>{title}</b>　<small>{title==='两期记录对照'?'本次减既往 · 影像未配准，不代表病情变化':'展开核对原文'}</small>
        {items.map((item,i)=><details key={i}><summary>{item.text}</summary>
          <SourceList ids={item.refs} evidence={data.evidence}/></details>)}
      </section>)}
    {data.outline && <figure className="case-outline">
      {data.evidence.some(row=>row.tool==='box_measure') ?
        <><img src={data.outline} alt="本次框选分割候选轮廓"/>
          <figcaption>青框为选区，红色为候选区域。请对照原图核对边界，未标定时仅记录像素。</figcaption></> :
        <><img src={data.outline} alt="本次超声分割候选轮廓"/>
          <figcaption>青色为候选轮廓，编号对应各区域读数。请核对目标边界，像素读数不可与报告毫米值直接比较。</figcaption></>}
    </figure>}
    {data.readings?.map(r=>r.tool==='histology'?<FieldMatches key={r.ref} record={r}/>:<details className="rad-reading" key={r.ref}>
      <summary>[{r.ref}] {r.prior?'既往 · ':data.trends?.length?'本次 · ':''}{names[r.tool]}　<small>{r.model} · {r.via} · {r.seconds} 秒</small></summary>
      <p>{r.text}</p>
      {r.preview && <figure>
        <img src={'data:image/png;base64,'+r.preview} alt={r.tool==='cxr'?'正位胸片灰度预览':r.tool==='lung'?'首个候选位置':'解剖结构掩膜示例'}/>
        <figcaption>{r.tool==='cxr'?'正位胸片灰度预览 · 模型评分使用中心裁剪图':
          (r.tool==='lung'?'黄框为最高分候选':'带色块的标签出现在本层')+' · 重排后的轴位示意图，方位请核对原始序列'}</figcaption>
      </figure>}
      {!!r.items.length && <>
        <small>{r.tool==='lung'?'按分数列出最多 10 个候选，位置从 1 开始计数':r.tool==='cxr'?'全部标签分数 · 不代表患病概率':'网格估算体积 · 按体积降序'}</small>
        <ul>{r.items.map((item,i)=><li key={item}>
          {r.legend?.[i] && <span className="rad-colour" style={{backgroundColor:'rgb('+r.legend[i].join(',')+')'}}/>}
          {item}</li>)}</ul>
      </>}
    </details>)}
    {data.roles.map(row=><details key={row.role}>
      <summary>{departments[row.role]}　<small>{row.degraded?'模型未完成':({check:'质控复查',missing:'缺少资料',pending:'依据待核',evidence:'已提取依据'})[row.status]}</small></summary>
      {!!row.fields?.length && <dl className="case-fields-read">{row.fields.map((f,i)=>
        <div key={i}><dt>{f.label}</dt><dd>{f.value} <small>[{f.ref}]</small></dd></div>)}</dl>}
      <p>独立分析　{row.text}</p>
      {row.fields?.some(f=>!row.refs.includes(f.ref)) && <details><summary>查看补充原文</summary>
        <SourceList ids={row.fields.map(f=>f.ref).filter(id=>!row.refs.includes(id))} evidence={data.evidence}/>
      </details>}
      <p>交叉复核　{row.review}</p>
      {row.followups?.map((job,i)=><p key={i} className="case-followup">{job.action}　{job.refs.map(r=>'['+r+']').join(' ')}</p>)}
      {!!row.comparisons?.length && <p>参与核对　{row.comparisons.map(i=>data.comparisons[i].title).join('、')}</p>}
      <small>收到 {data.deliveries.filter(([,to])=>to===row.role).map(([from])=>departments[from]).join('、')} 的意见</small>
      <details><summary>运行编号</summary><small>{row.runs.join(' / ')}</small></details>
    </details>)}
    {data.blocked ? <p className="assistant-error">请核对质控提示后重新会诊。</p> :
      <label><input type="checkbox" checked={verified} onChange={e=>verify(e.target.checked)}/>我已核对资料来源、分歧和缺项</label>}
    {data.snapshot && !data.blocked && <div className="case-pdf">
      {!!hasImages && <select aria-label="PDF 影像范围" value={images?'include':'none'} onChange={e=>include(e.target.value==='include')}>
        <option value="none">仅文字与原文索引</option><option value="include">附脱敏影像预览</option>
      </select>}
      <button className="primary" disabled={!verified || disabled || writing} onClick={pdf}>
        <Download/>{writing?'正在排版':'导出 PDF'}</button>
      <small>临时记录最多 12 份，保留 30 分钟。长期复核请点「保存病例」。</small>
      {pdfError && <div className="assistant-error" role="alert">{pdfError}</div>}
    </div>}
    <div className="row">
      {revise && <button className="link" disabled={disabled} onClick={revise}>补充资料重新会诊</button>}
      <button className="link" disabled={data.blocked || !verified} onClick={download}><Download/>导出会诊草稿</button>
    </div>
  </section>
}

