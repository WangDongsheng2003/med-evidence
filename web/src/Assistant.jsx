import { useEffect, useRef, useState } from 'react'
import { Bot, Paperclip, SendHorizontal, X, RotateCcw, FileText, ScanLine, SlidersHorizontal, Wrench } from 'lucide-react'
import { tools, planTask, routedSteps, executePlan } from './assistantPlan'
import { handlers, loadAttachment } from './assistantTools'
import {routeImage,nextTasks} from './routeImage'
import { uploadStudy, closeStudy } from './studies'
import { Study, FrameGrid, ToolStatus } from './Study'
import { collaborate, isJoint } from './collaboration'
import { request, historyTurn } from './client'
import { Consent } from './Knowledge'
import { Options, initialOptions, newSession, remember, DraftReview } from './AssistantOptions'
import { drawPreview } from './vision'
import { Modal, Notice, Answer } from './shared'
import { imagePoint, distance, mmPerPixel } from './calipers'
import { selection } from './maskEdit'
import { SaveTask } from './Tasks'
import { CaseForm, ConferenceProgress, ConferenceReport, SupplementForm } from './Conference'
import {editableCase} from './caseMemory.js'
import {duration} from './caseExecution.js'
import {caseRoute,propose,progressStep} from './agentFlow.js'
import {ReviewPlan,FollowAnswer} from './CaseAssistant.jsx'
import {CaseContinuation} from './CaseContinuation.jsx'
import {activeCaseTicket,clearCaseTicket,stageMaterial} from './mdt.js'
import {isBlock,stageBlocks} from './histology.js'
import { histologyIntent } from './histology.js'
import { auditLines, createCaseControl, isConsultation, prepareCase, runConference, imagingIntent, radiologyModes } from './mdt'
import './assistant.css'

const examples = {
  study:['检查影像质量和层间距','多层对照','描述当前切片'],
  none:['检索超声测量相关指南','像素间距缺失时如何记录面积？'],
  image:['描述图中明暗分布','观察图像边缘，说明看不清的地方'],
  thyroid:['测量大小，查找相关指南并生成观察草稿','描述图中明暗分布'],
  document:['查找文中关于测量的原句','定位随访相关段落'],
  report:['帮我核对报告缺了哪些字段','提取结节尺寸并查找相关指南'],
}
const names = {image:'通用图片',thyroid:'甲状腺超声',document:'文字资料',report:'甲状腺超声报告'}

function Preview({attachment}) {
  const canvas = useRef()
  useEffect(() => {drawPreview(canvas.current,attachment.image,attachment.region)},[attachment])
  return <canvas ref={canvas} aria-label="图片预览" />
}

function Calibrate({attachment,close,apply}) {
  const {image}=attachment
  const {width,height}=image
  const [points,setPoints]=useState([])
  const [mm,setLength]=useState('')
  const [checked,check]=useState(false)
  const ratio=points.length===2 && distance(points)>=10 && mmPerPixel(points,mm)
  return <Modal title="按图中标尺校准" close={close}>
    <p>依次点击同一标尺的两个刻度，间隔至少 10 像素。再次点击可重选。缺少可靠标尺请保留像素。</p>
    <div className="assistant-crop">
      <Preview attachment={{image,region:{x:0,y:0,w:width,h:height}}}/>
      <svg viewBox={'0 0 '+width+' '+height} preserveAspectRatio="none" aria-label="选择标尺两端"
        onClick={e=>{
          const p=imagePoint(e.clientX,e.clientY,e.currentTarget.getBoundingClientRect(),width,height)
          setPoints(points.length===1?[points[0],p]:[p])
          check(false)
        }}>
        {points.length===2 && <line x1={points[0].x} y1={points[0].y} x2={points[1].x} y2={points[1].y}
          stroke="#ffe478" strokeWidth="2" vectorEffect="non-scaling-stroke"/>}
        {points.map((p,i)=><circle key={i} cx={p.x} cy={p.y} r={width/120} fill="#ffe478"/>)}
      </svg>
    </div>
    <label>实际间距（mm）<input type="number" min="0" step="any" value={mm} onChange={e=>{setLength(e.target.value);check(false)}}/></label>
    <p>{ratio ? distance(points).toFixed(1)+' 像素，每像素 '+Number(ratio.toPrecision(6))+' mm' : '请选择两个有效刻度并填写正数。'}</p>
    <label><input type="checkbox" checked={checked} onChange={e=>check(e.target.checked)}/>已确认单位、横纵比例一致，标尺适用于目标区域</label>
    <div className="assistant-actions">
      <button className="quiet" onClick={()=>apply({})}>仅用像素</button>
      <button className="primary" disabled={!ratio || !checked} onClick={()=>apply({scale:[ratio,ratio],
        calibration:'手动标尺 · 参考长度 '+Number(mm)+' mm，行列间距均为 '+Number(ratio.toPrecision(6))+' mm，需复核。'})}>使用标定</button>
    </div>
  </Modal>
}

function Crop({attachment,close,apply}) {
  const {image,roi} = attachment
  const {width,height} = image
  const start = useRef()
  const [box,setBox] = useState(roi)
  const point = e => imagePoint(e.clientX,e.clientY,e.currentTarget.getBoundingClientRect(),width,height)
  function finish(e) {
    if (e.pointerId !== start.current?.id) return
    setBox(selection(start.current.p,point(e)))
    start.current = null
  }
  return <Modal title="框选目标" close={close}>
    <p className="small">在原图上拖动，框住目标并留出少量边缘。更改选区后需重新执行。</p>
    <div className="assistant-crop">
      <Preview attachment={{image,region:{x:0,y:0,w:width,h:height}}} />
      <svg viewBox={'0 0 ' + width + ' ' + height} preserveAspectRatio="none" aria-label="拖动框选目标"
        onPointerDown={e => {
          if (!e.isPrimary || e.button !== 0) return
          e.currentTarget.setPointerCapture(e.pointerId)
          start.current = {id:e.pointerId,p:point(e)}
        }}
        onPointerMove={e => {
          if (start.current?.id === e.pointerId) setBox(selection(start.current.p,point(e)))
        }} onPointerUp={finish} onPointerCancel={() => {start.current=null; setBox(roi)}}>
        {box && <rect x={box.x} y={box.y} width={box.w} height={box.h}
          fill="#23b5ab22" stroke="#ffe478" strokeWidth="2" vectorEffect="non-scaling-stroke" />}
      </svg>
    </div>
    <div className="assistant-actions">
      <button className="quiet" onClick={() => apply(null)}>恢复全图</button>
      <button className="primary" disabled={!box || box.w < 8 || box.h < 8}
        onClick={() => apply(box)}>使用选区</button>
    </div>
  </Modal>
}

function Step({step, open, inspect, boxReading}) {
  const {id,state,value,error,via} = step
  if (id === 'chat' && value) return <div className="assistant-answer">
    <div className="answer">{value.message}</div>
    <p className="small usage">{value.provider === 'deepseek' ? 'DeepSeek' : '本机模型'} · 日常对话</p>
  </div>
  if (id === 'answer' && value) return <div className="assistant-answer">
    <Answer data={{...value,answer:value.message}} open={open} />
  </div>
  return <section className="assistant-step">
    <div><b>{tools[id].label}</b><span data-state={state}>{state}</span>
      {Number.isFinite(step.ms) && <small>{duration(step.ms)}</small>}
      {via === 'fallback' && <span>按依赖顺序执行</span>}</div>
    {error && <p className="assistant-error">{error}</p>}
    {value?.text && <details><summary>核对提取的全文 · {value.text.length} 字</summary>
      <p>{value.text}</p></details>}
    {value?.preview && <img alt="候选分割轮廓" src={value.preview} />}
    {id==='box' && value?.overlay && <div className="box-result">
      <img alt="框选分割叠加图" src={value.overlay} />
      {boxReading?.lines && <svg viewBox={'0 0 '+boxReading.width+' '+boxReading.height}
        preserveAspectRatio="none" aria-label="最大区域中心长短径">
        {boxReading.lines.map(({a,b},i) => <line key={i} x1={a.x} y1={a.y} x2={b.x} y2={b.y}
          stroke={i ? '#fff' : '#ffe575'} strokeWidth="2" vectorEffect="non-scaling-stroke"/>)}
      </svg>}
    </div>}
    {id==='box' && value?.mask && <a className="link" href={value.mask} download="mask.png">下载原尺寸掩膜</a>}
    {value?.images && <FrameGrid images={value.images}/>}
    {id==='box_draft' && value?.message ? <div className="box-report">
      {value.message.split('\n').map((line,i)=>{
        const cut = line.indexOf('　')
        return cut===2 ? <div key={i}><b>{line.slice(0,cut)}</b><span>{line.slice(cut+1)}</span></div> :
          <p className="small" key={i}>{line}</p>
      })}
    </div> : value?.message && <p>{value.message}</p>}
    {['draft','box_draft'].includes(id) && value && <DraftReview value={value} />}
    {value?.preview && <button className="link" onClick={inspect}>在超声原图中修正或标定 ↗</button>}
    {!!value?.hits?.length && <details>
      <summary>查看 {value.hits.length} 条候选片段</summary>
      {value.hits.map((hit,i) => <div key={hit.evidence_id}>
        <p>{hit.snippet}</p>
        <button className="link" onClick={() => open(hit.evidence_id)}>[{i+1}] 第 {hit.page} 页 · 查看原文</button>
      </div>)}
    </details>}
    {value?.citations?.map(c => <button className="link" key={c.id} onClick={() => open(c.evidence_id)}>
      [{c.id}] {c.sources?.join(' · ') || '查看原文'} {c.page && '· 第 ' + c.page + ' 页'}</button>)}
  </section>
}

function summaryFacts(values) {
  if (values.measure) {
    const [region,reading,features,calibration] = values.measure.message.split('\n')
    return [reading,features].filter(Boolean).map(s=>region + '，' + s + '。'+(calibration || '未标定，仅供核对。'))
  }
  if (values.vision) return []
  const lines = (values.report || values.passages)?.message.split('\n') || []
  const hits = (values.refine || values.search)?.hits || []
  return [...lines,...hits.map((h,i)=> '候选原文 [' + (i+1) + ']　' + h.snippet)]
    .filter(s=>s && s.length<=500).slice(0,12)
}

function transcript(turns) {
  return turns.map(({question,steps,summary,trace,conference,followAnswer}) => {
    if (followAnswer) return {question,answer:[followAnswer.number+' · 第 '+followAnswer.revision+' 版',
      ...followAnswer.lines.map(l=>l.text+' '+l.refs.map(id=>'['+id+']').join(' '))].join('\n'),citations:[]}
    if (conference) return {question,answer:[conference.report,...auditLines(conference)].join('\n\n'),citations:[]}
    const citations = []
    const answer = steps.map(({id,state,value,error}) => {
      for (const item of value?.hits || value?.citations || []) {
        citations.push({...item,id:citations.length+1})
      }
      return [tools[id].label + ' · ' + state,error || value?.message].filter(Boolean).join('\n')
    }).join('\n\n')
    return {question,answer:[answer,trace?.join('\n'),summary].filter(Boolean).join('\n\n'),citations}
  })
}

export default function Assistant({open, managed, routing, inspectImage, catalog, follow, consumeFollow, connected}) {
  const [attachment,setAttachment] = useState(null)
  const [picker,setPicker] = useState(null)
  const [casePicker,setCasePicker]=useState(false)
  const [recognition,setRecognition] = useState(null)
  const [availableTools,setAvailableTools] = useState(null)
  useEffect(()=>()=>closeStudy(attachment?.study?.token),[attachment?.study?.token])
  const [cropping,setCropping] = useState(false)
  const [calibrating,setCalibrating]=useState(false)
  const [kind,setKind] = useState('none')
  const [text,setText] = useState('')
  const [turns,setTurns] = useState([])
  const [busy,setBusy] = useState('')
  const [error,setError] = useState('')
  const [plan,setPlan] = useState(null)
  const [generation,setGeneration] = useState(0)
  const [options,setOptions] = useState(initialOptions)
  const [settings,setSettings] = useState(false)
  const [more,setMore] = useState(false)
  const [caseForm,setCaseForm] = useState(false)
  const [appendDraft,setAppendDraft] = useState(null)
  const [continuation,setContinuation] = useState(null)
  const [proposal,setProposal]=useState(null)
  const [batch,setBatch]=useState(null)
  const [standalone,separate]=useState(false)
  const [caseData,setCaseData] = useState(null)
  const [caseProgress,setCaseProgress] = useState(null)
  const [retryCase,setRetryCase] = useState(false)
  const [interrupted,setInterrupted] = useState(activeCaseTicket)
  const caseControl = useRef()
  const [phase,setPhase] = useState('')
  const [preview,setPreview] = useState(null)
  const [partial,setPartial] = useState('')
  const key = useRef('')
  const initialized = useRef(false)
  const docs = catalog?.documents || []
  const {provider,scope,session} = options
  const current=turns.findLast(t=>t.conference)?.conference
  const inCase=!!current && !standalone
  const canContinue=inCase && !current.blocked && !!current.snapshot && caseData?.previousCase?.snapshot===current.snapshot &&
    !retryCase && !caseData.reattached
  const canAdd=(caseData?.bundle?.length || 0)<6
  const canAppend=canContinue && (canAdd || !!current.assessment?.binding_options?.length)
  const nextPlan=inCase && continuation?.snapshot===current.snapshot ? continuation : null
  const cloud = managed && provider === 'deepseek' && !attachment && !batch && !inCase
  const validScope = !(scope.collection || scope.source) || docs.some(d =>
    (!scope.collection || scope.collection === d.collection) && (!scope.source || scope.source === d.id))
  const cache = useRef({})
  const pending = useRef()
  const input = useRef()
  const list = useRef()
  useEffect(()=>{
    if (!routing || (!attachment?.image && !batch?.some(entry=>!entry.text))) return
    const controller=new AbortController()
    setAvailableTools(null)
    request('/assistant/tools',null,'GET',controller.signal).then(data=>{
      if (!controller.signal.aborted) setAvailableTools(data.tools.filter(t=>t.ready).map(t=>t.id))
    }).catch(()=>{})
    return ()=>controller.abort()
  },[attachment?.image,batch,routing])
  useEffect(()=>{
    if (!routing || !attachment?.image) return
    const controller = new AbortController()
    setRecognition({pending:true})
    routeImage(attachment,controller.signal).then(result=>{
      if (!controller.signal.aborted) {
        setRecognition(result)
        if (result.axes.modality) cache.current.route = result
      }
    }).catch(()=>{
      if (!controller.signal.aborted) setRecognition({message:'未能识别，可手动选择资料类型。'})
    })
    return ()=>controller.abort()
  },[attachment?.image,attachment?.study,routing])
  useEffect(() => () => attachment?.image?.close(),[attachment?.image])
  useEffect(() => () => {
    caseControl.current?.detach()
    pending.current?.abort()
  },[])
  useEffect(() => {
    const log = list.current
    if (!log) return
    if (turns.at(-1)?.conference && !phase && !continuation) {
      const article = log.querySelector('article:last-of-type')
      if (article) log.scrollTop += article.getBoundingClientRect().top - log.getBoundingClientRect().top - 12
    } else log.scrollTop = log.scrollHeight
  },[turns,partial,phase,continuation?.prompt])
  useEffect(() => {
    if (!connected || busy) return
    if (follow) {
      initialized.current = true
      consumeFollow()
      if (canReset()) {
        if (follow.caseArchive) restoreCase(follow.caseArchive)
        else load({provider:follow.provider,scope:follow.scope,session:follow.session})
      }
    } else if (!initialized.current) {
      initialized.current = true
      try {
        if (!attachment && !turns.length && sessionStorage.getItem('assistant-session')) load(options)
      } catch { /* history loading is optional */ }
    }
  },[connected,follow,busy])
  const question = text.trim()
  const modes=radiologyModes(attachment,kind)
  const consultIntent = routing && (isConsultation(question) || !!imagingIntent(question,modes) ||
    (kind==='image' && histologyIntent(question)))
  const command=routing && caseRoute({question,kind,consult:consultIntent,active:!!current,batch,standalone,
    modality:recognition?.axes?.modality?.code,roi:attachment?.roi})
  const routeError=command==='deny'?'请移除密钥，仅提出资料整理、影像观察或原文核对任务。':
    command==='clarify'?'多份附件用于同一病例的联合核对。单独检索请移除这组附件。':''
  const waiting=command==='prepare' && recognition?.pending
  const useCase=!!command && !routeError
  let steps = [], problem = ''
  try {
    steps = planTask(kind, question, {...cache.current,roi:attachment?.roi}, plan)
    if (steps.includes('box') && !attachment?.roi) {
      problem = '请先点「框选目标」，拖框后选择「使用选区」。'
      steps = []
    }
  }
  catch (err) { problem = err.message }

  function change(value) {
    setText(value)
    setPlan(null)
    setError('')
  }
  function reset(next, type) {
    setProposal(null)
    setContinuation(null)
    setBatch(null)
    separate(false)
    setCaseData(null)
    setAppendDraft(null)
    setRetryCase(false)
    setCaseForm(false)
    if (next && !attachment) {
      key.current = ''
      const local = {scope:{...scope},provider:'local',session:session ? newSession() : ''}
      setOptions(local)
      remember(local)
    }
    cache.current = {}
    if (next?.image!==attachment?.image || next?.study!==attachment?.study) setRecognition(null)
    else if (recognition?.axes?.modality) cache.current.route = recognition
    setAttachment(next)
    setKind(type)
    setGeneration(n => n+1)
    setTurns([])
    change('')
  }
  function fresh() {
    if (!canReset()) return
    const next = {...options, session:session ? newSession() : ''}
    reset(null,'none')
    setOptions(next)
    remember(next)
  }
  function reopenCase(result,inputs,archiveSignature) {
    const editable=editableCase(result,inputs)
    reset(null,'none')
    key.current=''
    const local={provider:'local',scope:result.reference_scope || {source:'',collection:''},session:session?newSession():''}
    setOptions(local)
    remember(local)
    setCaseData(editable)
    setTurns([{question:result.case.question,steps:[],conference:{...result,restored:true,
      archiveSignature,memoryAtRestore:result.memory?.count || 0,needsFiles:editable.needsFiles}}])
  }
  async function recoverCase(discard=false) {
    if (!interrupted || busy || (!discard && !canReset())) return
    const controller=new AbortController()
    pending.current=controller
    const control=createCaseControl(controller.signal,flow=>setCaseProgress(flow))
    caseControl.current=control
    setBusy(discard?'正在停止会诊':'正在恢复会诊')
    setError('')
    try {
      const ticket=interrupted
      if (discard) {
        try {await request('/assistant/mdt/control',{ticket,action:'cancel'},'POST',controller.signal)}
        catch (err) {if (err.status!==404) throw err}
        clearCaseTicket(ticket)
      } else {
        control.record('连接原会诊',{ticket})
        const {result,inputs}=await runConference({ticket},controller.signal,
          (message,event)=>control.record(message,{...event,step:progressStep(event)}),control,true)
        controller.signal.throwIfAborted()
        reopenCase(result,inputs)
      }
    } catch (err) {
      if (controller.signal.aborted) await control.waitForStop()
      setError(controller.signal.aborted?'已停止原会诊。':err.message)
    } finally {
      control.close()
      caseControl.current=null
      setInterrupted(activeCaseTicket())
      setCaseProgress(null)
      setBusy('')
    }
  }
  async function restoreCase(record) {
    setBusy('正在校验病例')
    setError('')
    const controller=new AbortController()
    pending.current=controller
    try {
      const {result,inputs}=await request('/assistant/mdt/restore',record,'POST',controller.signal)
      controller.signal.throwIfAborted()
      reopenCase(result,inputs,record.signature)
    } catch(err) {if (!controller.signal.aborted) setError(err.message)}
    finally {setBusy('')}
  }
  async function load(next) {
    setSettings(false)
    if (next.session && (!/^[\p{L}\p{N}_-]{1,64}$/u.test(next.session) || /^sk-/i.test(next.session))) {
      setError('请使用不超过 64 位的文字、数字、下划线或短横线作为会话名。')
      return
    }
    if (!managed && (next.provider !== 'local' || next.scope.source || next.scope.collection)) {
      setError('当前服务不支持此会话范围。')
      return
    }
    setBusy('载入会话')
    const controller = new AbortController()
    pending.current = controller
    try {
      const params = new URLSearchParams({...next.scope,session:next.session,provider:next.provider})
      const url = managed ? '/qa/history?' + params : '/sessions/' + encodeURIComponent(next.session) + '/history?answers=true'
      const saved = next.session ? (await request(url,null,'GET',controller.signal)).turns : []
      controller.signal.throwIfAborted()
      if (next.provider !== provider) key.current = ''
      reset(null,'none')
      setOptions(next)
      remember(next)
      setTurns(saved.map(row => ({question:row.question,steps:[{id:'answer',state:'完成',
        value:{...historyTurn(row),message:row.answer}}]})))
    } catch (err) { if (!controller.signal.aborted) setError(err.message) }
    finally {setBusy('')}
  }
  function canReset() {
    return !busy && (!turns.length || window.confirm('这将清空当前助手对话和临时结果，继续吗？'))
  }
  function linkImage(next) {
    setContinuation(null)
    cache.current={}
    setRecognition(null)
    setAttachment(next)
    setKind(next.kind)
    setCaseData(previous=>({...previous,reattached:true,role:next.study?'radiology':'',
      team:next.study && !previous.team.includes('radiology')?['radiology',...previous.team]:previous.team}))
    change('')
    setCaseForm(true)
  }
  async function attach(files,forCase=false) {
    const [file] = files
    if (!file || busy) return
    if (forCase) {
      if (!caseData?.previousCase || attachment ||
          !window.confirm('确认影像属于当前病例 '+caseData.previousCase.number+'，并已脱敏？')) return
    } else if (!canReset()) return
    setBusy('读取附件')
    setError('')
    const controller = new AbortController()
    pending.current = controller
    try {
      if (files.every(f=>/\.(dcm|dicom|nii|nii\.gz)$/i.test(f.name) || !f.name.includes('.'))) {
        setBusy('解析影像')
        const study = await uploadStudy(files,controller.signal)
        if (!controller.signal.aborted) {
          setCasePicker(forCase)
          setPicker(study)
        } else closeStudy(study.token)
        return
      }
      if ((files.length>1 || files.some(isBlock)) && routing && !forCase && files.every(f=>/\.(png|jpg|jpeg|pdf|txt|tiff?)$/i.test(f.name))) {
        const ordinary=files.filter(f=>!isBlock(f))
        if (ordinary.length>6) throw new Error('一次最多添加 6 份同一病例的报告或图片。')
        const blocks=await stageBlocks(files,controller.signal,setBusy)
        const bundle=[]
        for (const item of ordinary) {
          setBusy('识别资料 '+(bundle.length+1)+' / '+ordinary.length)
          bundle.push(await stageMaterial(item,controller.signal))
          controller.signal.throwIfAborted()
        }
        controller.signal.throwIfAborted()
        if (blocks) bundle.push(blocks)
        reset(null,'none')
        setBatch(bundle)
        setCaseData({bundle:bundle.filter(e=>!e.blocks),blocks:blocks?.blocks})
        change(!turns.length && question ? question : '综合分析这些资料，核对各科记录并生成报告')
        return
      }
      if (files.length>1) throw new Error('请分开添加检查序列与普通附件。')
      if (forCase && !/\.(png|jpe?g)$/i.test(file.name)) throw new Error('请选择影像文件，文字资料请在会诊表单中添加。')
      const next = await loadAttachment(file)
      if (controller.signal.aborted) next.image?.close()
      else if (forCase) linkImage(next)
      else {
        reset(next,next.kind)
        if (!turns.length && !attachment && !batch) change(text)
      }
    } catch (err) {
      if (controller.signal.aborted) return
      setError(err.name === 'InvalidStateError' ? '图片无法解码，请检查文件。' : err.message)
    } finally {setBusy('')}
  }
  async function suggest() {
    const controller = new AbortController()
    pending.current = controller
    setBusy('正在规划')
    setError('')
    try {
      const result = await request('/ultrasound/plan',{instruction:question},'POST',controller.signal)
      planTask(kind,question,cache.current,result)
      if (!controller.signal.aborted) setPlan(result)
    } catch (err) {
      if (!controller.signal.aborted) setError(err.message + ' 可继续使用默认计划。')
    } finally {setBusy('')}
  }
  async function convene(config,documents=null,bindings=[],task=null) {
    if (busy) return
    if (task && (!canContinue || task!==nextPlan?.work)) return
    if (activeCaseTicket()) {
      setCaseForm(false)
      setProposal(null)
      setInterrupted(activeCaseTicket())
      setError('请先恢复或放弃上次中断的会诊。')
      return
    }
    if (!config.previousCase && !validScope) {
      setError('文献范围已失效，请在对话设置中重新选择。')
      setProposal(null)
      setCaseForm(false)
      return
    }
    setProposal(null)
    setBatch(null)
    separate(false)
    const controller = new AbortController()
    const signal = controller.signal
    pending.current = controller
    const editable={...config,whole:null,previousFiles:null,paired:false}
    if (task) editable.referenceQuery=task.query
    if (documents) {
      editable.bundle=[...(config.bundle || []),...documents]
      editable.team=[...new Set([...config.team,...documents.map(d=>d.role)])]
    } else {
      setCaseData(editable)
      setAppendDraft(null)
    }
    setRetryCase(false)
    const control=createCaseControl(signal,flow=>{
      setPhase(flow.status==='paused'?'会诊已暂停':flow.stage)
      setCaseProgress({...flow,lookup:!!editable.referenceQuery?.trim()})
    })
    caseControl.current=control
    const progress=(message,event)=>{
      if (!signal.aborted) {
        control.record(message,{...event,step:progressStep(event||{})})
      }
    }
    setCaseForm(false)
    setBusy('会诊中')
    progress('主智能体核对资料')
    let body
    setError('')
    try {
      let outline
      const localFigures={}
      const preparation=[]
      if (documents) {
        body={snapshot:current.snapshot,confirmed:true,documents:documents.map(({text,role})=>({text,role}))}
        if (task) body.task=task
        if (bindings.length) body.bindings=bindings
      } else {
        body=await prepareCase({...config,control,onOutline:image=>{outline=image},onTool:event=>preparation.push(event),
          onFigure:(ref,content)=>{localFigures[ref]=content}},attachment,kind,cache.current,signal,progress)
      }
      signal.throwIfAborted()
      if (!documents && !body.revision_of && (scope.source || scope.collection)) body.reference_scope={...scope}
      const conference=await runConference(body,signal,progress,control)
      conference.preparation=preparation
      conference.localFigures=localFigures
      if (documents && current.restored) conference.restored=true
      if (outline) conference.outline=outline
      signal.throwIfAborted()
      setCaseData({...editable,question:conference.case.question,previousCase:{number:conference.case.number,revision:conference.case.revision,
        snapshot:conference.snapshot},followups:Object.fromEntries(conference.roles.map(r=>[r.role,r.followups]))})
      if (!conference.replans && control.replans?.length) conference.replans=control.replans
      setAppendDraft(null)
      setContinuation(null)
      const prompt=task?nextPlan.labels.join('、'):documents?(documents.length?'追加 '+documents.length+' 份原文，复核资料关联':'核对影像与报告目标'):config.question
      setTurns(old=>[...old.slice(-19),{question:prompt,steps:[],conference}])
      change('')
    } catch(err) {
      if (signal.aborted) {
        setBusy('正在停止会诊')
        await control.waitForStop()
      }
      if (documents) setAppendDraft(documents.length?documents:null)
      else setRetryCase(!activeCaseTicket())
      setInterrupted(activeCaseTicket())
      setError(signal.aborted ? (task?'本轮已停止，上一版仍可查看。请修改计划后重新确认。':'已停止会诊，未生成报告。') :
        activeCaseTicket()?'连接已中断，可尝试继续原会诊。':err.message)
    } finally {
      closeStudy(body?.previous_imaging?.token)
      control.close()
      caseControl.current=null
      setCaseProgress(null)
      setPhase('')
      setBusy('')
    }
  }
  function runNext(work) {
    if (!canContinue || work!==nextPlan?.work || busy) return
    if (work.steps.includes('append')) {
      const suggestion=work.role?{role:work.role,text:'请补充对应的脱敏原件，核实后再继续。'}:null
      setCaseForm({suggestion,task:work})
    } else convene(caseData,[],[],work)
  }
  async function executeCase(suggestion) {
    const prompt=suggestion || question
    if (!suggestion && (command==='manual' || command==='revise')) {
      setContinuation(null)
      setCaseForm(true)
      return
    }
    const controller=new AbortController()
    pending.current=controller
    const signal=controller.signal
    setBusy(inCase?'核对本例记录':'规划会诊')
    setError('')
    try {
      if (inCase) {
        const {memory,continuation:proposal,...response}=await request('/assistant/mdt/follow',
          {question:prompt,snapshot:current.snapshot,interactive:true,draft:nextPlan?.work},'POST',signal)
        signal.throwIfAborted()
        const {number,revision}=current.case
        const anchor=turns.find(t=>t.conference===current)
        const recent=turns.slice(-19)
        const retained=recent.includes(anchor)?recent:[anchor,...recent.slice(1)]
        if (proposal) {
          setContinuation(proposal.kind==='cancel'?null:{...proposal,snapshot:current.snapshot,prompt})
          setTurns([...retained,{question:prompt,steps:[],summary:proposal.kind==='cancel'?proposal.message:undefined}])
        } else {
          const next={question:prompt,steps:[],followAnswer:{...response,number,revision}}
          setTurns([...retained.map(t=>t===anchor?{...t,conference:{...current,memory}}:t),next])
        }
        change('')
      } else {
        const entries=await propose({question,kind,attachment,bundle:batch,cache:cache.current,recognition,signal,phase:setBusy})
        signal.throwIfAborted()
        setProposal({question,entries,mode:imagingIntent(question,modes)})
      }
    } catch (err) {if (!signal.aborted) setError(err.message)}
    finally {setBusy('')}
  }
  async function execute(retry) {
    if (!retry && (busy || routeError || !connected)) return
    if (!retry && useCase) return executeCase()
    const last = turns.at(-1)
    const task = retry ? last.question : question
    let ids = retry ? last.steps.map(s => s.id).filter(id => id !== 'refine') : steps
    if (busy || !ids.length || !connected || !validScope || (recognition?.pending && ids.includes('route'))) return
    const earlier = retry ? turns.slice(0,-1) : turns.slice(-19)
    const history = earlier.flatMap(t => {
      const answer = t.steps.find(s => s.id === 'vision')?.value?.message
      return answer ? [{question:t.question,answer}] : []
    })
    const controller = new AbortController()
    const signal = controller.signal
    pending.current = controller
    const available = {...cache.current,roi:attachment?.roi}
    if (retry) for (const s of last.steps) if (s.value && !['draft','box_draft'].includes(s.id)) available[s.id] = s.value
    const approve = info => new Promise((resolve,reject) => {
      const cancel = () => {setPreview(null);setText(task);reject(new Error('已取消发送'))}
      signal.addEventListener('abort',cancel,{once:true})
      setPreview({info,cancel,confirm:secret => {
        signal.removeEventListener('abort',cancel)
        setPreview(null)
        key.current = secret
        resolve(secret)
      }})
    })
    const chatHistory = earlier.flatMap(t => {
      const answer = t.steps.find(s => s.id === 'chat')?.value?.message
      return answer ? [{question:t.question,answer:answer.slice(0,500)}] : []
    }).slice(-2)
    const actions = handlers({kind,question:task,attachment,history,chatHistory,signal,managed,scope,
      modality:available.route?.axes?.modality,
      session,provider,approve,onText:(event,chunk) => {
        if (!signal.aborted) setPartial(p=>event === 'delta' ? p+chunk+'\n' : chunk+'\n')
      }})
    let progress = []
    let summary = ''
    let trace
    const order = []
    const started = new Map()
    const show = () => setTurns([...earlier,{question:task,steps:progress,summary,trace}])
    setBusy('正在执行')
    setError('')
    try {
      if (routing && !retry && !plan && !ids.includes('route') && !ids.includes('box') && (kind!=='study' || ids.at(-1)==='series')) {
        setBusy('理解任务')
        let intent
        try {
          intent = (await request('/assistant/intent',{kind,question:task},'POST',signal)).intent
        } catch { signal.throwIfAborted() }
        signal.throwIfAborted()
        ids = routedSteps(kind,task,available,intent,earlier.at(-1)?.steps.some(s=>s.id==='answer'))
        setBusy('正在执行')
      }
      if (!retry || text.trim() === task) change('')
      progress = ids.map(id => ({id,state:'等待'}))
      show()
      if (session && ids.includes('answer')) remember(options)
      const execution = {kind,question:task,steps:ids,signal,previous:available,
        decide:body => request('/assistant/next',body,'POST',signal),
        run:(id,values) => actions[id](values),
        update(id,state,value,error,via) {
          if (state==='执行中') started.set(id,performance.now())
          const ms=state!=='执行中' && started.has(id)?performance.now()-started.get(id):undefined
          if (id==='route' && value) {
            setRecognition(value)
            if (value.axes.modality) cache.current.route = value
          }
          if (value && ['segment','measure','read','box','box_measure'].includes(id)) {
            if (id==='box') {
              delete cache.current.segment
              delete cache.current.measure
            }
            if (id==='segment') {
              delete cache.current.box
              delete cache.current.box_measure
            }
            cache.current[id] = value
          }
          if (!order.includes(id)) order.push(id)
          const current = {id,state,value,error,via,ms}
          progress = [...order.map(key=>key===id ? current : progress.find(s=>s.id===key)),
            ...progress.filter(s=>!order.includes(s.id))]
          show()
        }}
      if ((routing || ids.includes('box')) && isJoint(kind,ids)) {
        const result = await collaborate(execution,body=>request('/assistant/review',body,'POST',signal),setBusy)
        signal.throwIfAborted()
        summary = result.summary
        trace = result.trace
        show()
        return
      }
      const {values,errors} = await executePlan(execution)
      if (routing && !Object.keys(errors).length && !values.draft && !values.box_draft && !values.answer && !values.chat) {
        const facts = summaryFacts(values)
        if (facts.length) {
          setBusy('整理结果')
          try {
            const {index} = await request('/assistant/summary',{question:task,facts},'POST',signal)
            if (!signal.aborted && Number.isInteger(index) && facts[index]) {
              summary = facts[index]
              show()
            }
          } catch { /* Raw tool output remains available. */ }
        }
      }
    } catch (err) {
      progress = progress.map(s => s.value || s.error ? s : {...s,state:'已停止',error:'未完成'})
      if (progress.length) show()
      if (!signal.aborted) setError(err.message)
    } finally {setBusy(''); setPartial('')}
  }
  const failed = turns.at(-1)?.steps.some(s => s.error)
  const suggestions = availableTools && attachment?.image ?
    nextTasks(kind,availableTools,attachment.study?.series[attachment.study.id].count,recognition?.axes?.modality?.code,!!attachment.roi) :
    examples[kind]
  const specialist = []
  if (routing && modes.includes('mri') && availableTools?.includes('mri'))
    specialist.push('分割 MRI 解剖结构')
  if (routing && modes.includes('anatomy') && availableTools?.includes('anatomy'))
    specialist.push('分割 CT 解剖结构')
  if (routing && modes.includes('lung') && availableTools?.includes('lung'))
    specialist.push('检测胸部 CT 肺结节候选')
  if (routing && modes.includes('cxr') && availableTools?.includes('cxr') &&
      (attachment?.study || recognition?.axes?.modality?.code==='xray'))
    specialist.push('分析正位胸片标签')
  function inspect(segment) {
    const {file,image} = attachment
    inspectImage({file:new Blob([file],{type:file.type}),width:image.width,height:image.height,
      segment:{result:segment.result,padded:true,threshold:50,roi:attachment.roi}})
  }
  return <div className="assistant">
    {proposal && <ReviewPlan proposal={proposal} attachment={attachment} modes={modes} kind={kind} recognition={recognition} available={availableTools} close={()=>setProposal(null)}
      scopeLabel={docs.find(d=>d.id===scope.source)?.title || scope.collection}
      adjust={config=>{change(config.question);setCaseData(config);setProposal(null);setCaseForm(true)}} start={convene}/>}
    {(caseForm==='append' || caseForm?.suggestion || caseForm?.task) && canAppend && <SupplementForm data={current} initial={appendDraft}
      suggestion={caseForm?.suggestion}
      labels={caseForm?.task?nextPlan?.labels:null}
      close={()=>{setCaseForm(false);setAppendDraft(null)}} start={(items,bindings)=>convene(caseData,items,bindings,caseForm?.task)}/>}
    {caseForm===true && <CaseForm attachment={attachment} kind={kind} cache={cache.current} question={question}
      previous={caseData} close={()=>setCaseForm(false)} start={convene}/>}
    {picker && <Study value={picker} close={()=>{
      if (picker.token!==attachment?.study?.token) closeStudy(picker.token)
      setCasePicker(false)
      setPicker(null)
    }} apply={next=>{
      if (casePicker) linkImage(next)
      else reset(next,'study')
      setCasePicker(false)
      setPicker(null)
    }}/>}
    {settings && <Options options={options} managed={managed} docs={docs} close={()=>setSettings(false)}
      apply={next=>{if (!turns.some(t=>t.steps.some(s=>s.id!=='answer')) || canReset()) load(next)}} />}
    {preview && <Consent preview={preview.info} saved={key.current} close={preview.cancel} confirm={preview.confirm} />}
    {more && <Modal title="更多工具" close={()=>setMore(false)}>
      <div className="agent-extra" onClick={()=>setMore(false)}>
        <a href="#ultrasound">超声原图<span>修正轮廓、手动标定、编辑观察草稿</span></a>
        <a href="#measure">影像测量<span>导入二值掩膜，核对像素间距与面积</span></a>
        <a href="#reports">报告工具<span>导入两次报告，核对并配对记录</span></a>
      </div>
      <ToolStatus/>
    </Modal>}
    {calibrating && <Calibrate attachment={attachment} close={()=>setCalibrating(false)} apply={value=>{
      if (!canReset()) return
      reset({...attachment,scale:null,calibration:null,...value},kind)
      setText(text)
      setCalibrating(false)
    }}/>}
    {cropping && <Crop attachment={attachment} close={() => setCropping(false)} apply={roi => {
      if (!canReset()) return
      const {width,height} = attachment.image
      reset({...attachment,roi,region:roi || {x:0,y:0,w:width,h:height}},kind)
      setText(text)
      setCropping(false)
    }} />}
    <div className="intro">
      <div><h1>智能助手</h1></div>
      <div className="actions">
        {!!turns.length && <SaveTask key={generation} kind="assistant" disabled={!!busy}
          snapshot={() => ({summary:turns.length + ' 轮任务',data:{items:transcript(turns),scope,
            source:docs.find(d=>d.id===scope.source)?.title,
            session:!attachment && turns.some(t=>t.steps.some(s=>s.id==='answer' && s.value)) ? session : '',
            provider:cloud && turns.some(t=>t.steps.some(s=>['answer','chat'].includes(s.id))) ? provider : 'local'}})} />}
        <button className="quiet" onClick={()=>setMore(true)}><Wrench />更多工具</button>
        <button className="secondary" disabled={!!busy} onClick={fresh}>
          <RotateCcw />新任务</button>
      </div>
    </div>
    {interrupted && !busy && <section className="case-memory memory-actions" role="status">
      <span>上次会诊的连接已中断。可在本机服务运行期间尽快恢复，暂停上限为 10 分钟。</span>
      <button className="primary" disabled={!connected} onClick={()=>recoverCase()}>恢复中断会诊</button>
      <button className="link" disabled={!connected} onClick={()=>recoverCase(true)}>停止并放弃</button>
    </section>}
    <section className="card assistant-box">
      <div ref={list} className="assistant-list" role="log" aria-label="助手执行记录">
        {!turns.length && !caseProgress && <div className="empty">
          <Bot /><h2>{batch?'已整理 '+batch.length+' 份病例资料':attachment ? '想核对这份资料的哪些内容？' : '今天想核对什么？'}</h2>
          <p>{batch?'确认下方任务后，助手会按资料分派科室。':attachment ? '选择下方示例，或直接输入任务。' : routing ? '直接提问，或添加同一病例的脱敏资料，告诉我需要核对什么。' : '直接聊天、提问查文献，或添加脱敏影像和报告。'}</p>
          {attachment?.image && recognition && <div className="image-routing" role="status">
            {recognition.pending ? '正在本机识别影像…' :
              <><span>{recognition.message}</span>
              {kind==='image' && recognition.axes?.modality?.code==='ultrasound' &&
                <button className="link" disabled={!!busy} onClick={()=>{reset(attachment,'thyroid');change(text)}}>确认是甲状腺超声</button>}
              </>}
          </div>}
          <div className="examples">{(batch?[]:[...(routing && attachment?.image?['帮我分析一下这张图片']:[]),...specialist,...suggestions,...(routing && attachment ?
            [kind==='thyroid'?'测量目标区域，结合相关指南生成报告':'综合分析这份资料，核对证据并生成报告']:[])]).map(q =>
            <button className="secondary" key={q} disabled={!!busy} onClick={() => change(q)}>{q}</button>)}</div>
        </div>}
        {turns.map((turn,i) => <article key={turn.conference?.snapshot || i}>
          <div className="bubble">{turn.question}</div>
          {turn.conference && <ConferenceReport key={turn.conference.snapshot} open={open} data={turn.conference} disabled={!!busy}
            append={turn.conference===current && canAppend ? suggestion=>setCaseForm({suggestion}) : null}
            relink={turn.conference===current && turn.conference.restored && !attachment ? files=>attach(files,true) : null}
            revise={turn.conference===current && caseData ? ()=>setCaseForm(true) : null} />}
          {turn.followAnswer && <FollowAnswer answer={turn.followAnswer} open={open}/>}
          {turn.steps.length > 1 && <details className="agent-log"><summary>{turn.trace ? '协作记录' : '执行过程'} · {turn.steps.length} 步</summary>
            {turn.trace?.map((line,i)=><div key={i}>{line}</div>)}
            {turn.steps.map(s=><div key={s.id}>{tools[s.id].label} · {s.state}　
              {({model:'本机函数调用',rule:'直接执行',guard:'依赖检查',fallback:'本机规则',cache:'本轮复用',replan:'零命中补查'})[s.via]}</div>)}
          </details>}
          {turn.steps.filter(s=>s.error || !['inspect','series'].includes(s.id) || s===turn.steps.at(-1))
            .map(s => <Step key={s.id} step={s} open={open} inspect={() => inspect(s.value)}
              boxReading={turn.steps.find(t=>t.id==='box_measure')?.value} />)}
          {turn.summary && <div className="assistant-answer"><b>{turn.trace ? '复核结果' : '结果摘要'}</b><p style={{whiteSpace:'pre-wrap'}}>{turn.summary}</p></div>}
        </article>)}
        {nextPlan && !caseProgress && <CaseContinuation data={current} plan={nextPlan} disabled={!!busy || !connected}
          editing={!!question} permit={canContinue} canAdd={canAdd} send={executeCase} run={runNext} update={setContinuation}
          cancel={()=>{setContinuation(null);setAppendDraft(null);change('')}}
          review={()=>{change(nextPlan.kind==='image'?nextPlan.prompt:'');setContinuation(null);setCaseForm(true)}}/>}
        {partial && <p className="qaPartial">{partial}</p>}
        {caseProgress && <ConferenceProgress flow={caseProgress} toggle={()=>caseControl.current?.toggle()}/>}
        {retryCase && !busy && caseData && <button className="link" onClick={()=>setCaseForm(true)}>核对资料并重试会诊</button>}
        {phase && !caseProgress && <p role="status" className="qaPartial">{phase}</p>}
        {failed && !busy && <button className="link" onClick={() => execute(true)}>
          <RotateCcw />重试未完成步骤</button>}
      </div>
      <div className="assistant-controls">
        {batch && <div className="case-context">同一病例 · {batch.length} 份资料<button className="link" disabled={!!busy}
          onClick={()=>reset(null,'none')}>移除本组</button></div>}
        {current && <div className="case-context">
          <b>{inCase?current.case.number+' · 第 '+current.case.revision+' 版':'已退出病例追问'}</b>
          {nextPlan && <span>{caseProgress?'可停止本轮后修改计划':'可以继续输入，修改待执行计划'}</span>}
          {inCase && !nextPlan && <>{(current.blocked?['哪些记录有冲突？','查看对应原文']:
            current.plan?.receipts?.length?['查看科室回执','还需要补充什么资料？']:['查看对应原文']).map(q=>
            <button className="link" key={q} disabled={!!busy} onClick={()=>change(q)}>{q}</button>)}
            {canContinue && <button className="link" disabled={!!busy || !!question} onClick={()=>executeCase('继续')}>下一步</button>}
            {canAppend && <button className="link" disabled={!!busy}
              onClick={()=>setCaseForm('append')}>{appendDraft?'重新核对追加原文':
                current.assessment?.binding_options?.length?'追加原文 / 核对目标':'追加原文'}</button>}
            <button className="link" disabled={!!busy} onClick={()=>setCaseForm(true)}>补充会诊</button></>}
          <button className="link" disabled={!!busy} onClick={()=>{setContinuation(null);separate(inCase);change('')}}>{inCase?'退出追问':'返回病例追问'}</button>
        </div>}
        {attachment && !inCase && <div className="assistant-file">
          {attachment.image ? <Preview attachment={attachment} /> : <FileText />}
          <div><b>{attachment.file.name}</b>
            {attachment.study ? <button className="link" disabled={!!busy}
              onClick={()=>canReset() && setPicker(attachment.study)}>查看序列与切片</button> :
            <select aria-label="资料类型" value={kind} disabled={!!busy} onChange={e => {
              if (canReset()) reset(attachment,e.target.value)
            }}>
              {(attachment.image ? ['image','thyroid'] : ['document','report']).map(k =>
                <option key={k} value={k}>{names[k]}</option>)}
            </select>}
          </div>
          {attachment.image && !attachment.study && <button className="link" disabled={!!busy} onClick={()=>setCalibrating(true)}>
            {attachment.scale?'修改标定':'标尺校准'}</button>}
          {attachment.study && <small>{attachment.scale?'已标定 · '+attachment.study.series[attachment.study.id].calibration:'仅预览图像素'}</small>}
          {attachment.image && <button className="link" disabled={!!busy} onClick={() => setCropping(true)}>
            {attachment.roi ? '修改选区' : '框选目标'}</button>}
          {attachment.roi && <button className="link" disabled={!!busy}
            onClick={() => change(cache.current.box ? '测量框选结果' : '框选分割并测量大小')}>
            {cache.current.box ? '测量框选结果' : '框选分割并测量'}</button>}
          <button className="quiet" aria-label="移除附件" disabled={!!busy}
            onClick={() => canReset() && reset(null,'none')}><X /></button>
        </div>}
        <Notice text={error} />
        {!validScope && <Notice text="原文献范围已失效，请在对话设置中重新选择。" />}
        <form onSubmit={e => {e.preventDefault();execute(false)}}>
          <textarea aria-label="助手任务" value={text} rows={2} disabled={!!busy} maxLength={300}
            onKeyDown={e => {
              if (e.key==='Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
                e.preventDefault()
                execute(false)
              }
            }}
            placeholder={nextPlan?'例如，加上时间线，取消查指南…':inCase?'追问本例，或输入“结合指南生成综合报告”…':turns.length ? '继续输入任务或追问…' : '输入问题，或添加同一病例的资料…'}
            onChange={e => change(e.target.value)} />
          <div className="assistant-actions">
            <input hidden multiple type="file" ref={input} accept=".pdf,.txt,.png,.jpg,.jpeg,.tif,.tiff,.dcm,.dicom,.nii,.nii.gz,application/dicom" aria-label="选择助手附件"
              onChange={e => {attach(Array.from(e.target.files));e.target.value=''}} />
            {!inCase && <button type="button" className="quiet" disabled={!!busy} onClick={() => input.current.click()}>
              <Paperclip />{attachment || batch ? '更换资料' : '添加资料'}</button>}
            {routing && !inCase && <button type="button" className="quiet case-open" disabled={!!busy || !connected}
              onClick={()=>setCaseForm(true)}>MDT 会诊</button>}
            {!attachment && !batch && !inCase && <button type="button" className="quiet" aria-label="对话设置" disabled={!!busy}
              onClick={()=>setSettings(true)}><SlidersHorizontal />{cloud ? 'DeepSeek' : '本地模型'} · {session ? '多轮' : '单次'}</button>}
            {cloud && key.current && <button type="button" className="quiet" onClick={()=>{
              key.current='';setError('已清除本页密钥。')
            }}>清除临时密钥</button>}
            {!inCase && !useCase && kind === 'thyroid' && !steps.includes('box') && <button className="link" type="button" disabled={!!busy || !question || !!problem || question.length>200}
              onClick={() => plan ? setPlan(null) : suggest()}><ScanLine />{plan ? '恢复默认' : '本机模型规划'}</button>}
            {busy ? <button type="button" className="secondary" disabled={['读取附件','正在停止会诊'].includes(busy)}
              onClick={() => pending.current?.abort()}>{busy}{!['读取附件','正在停止会诊'].includes(busy) && ' · 停止'}</button> :
              <button className="primary" disabled={!connected || !!routeError || (!useCase && (!validScope || !steps.length || (recognition?.pending && steps.includes('route'))))}>
                <SendHorizontal />{command==='prepare'?'查看计划':command==='manual'||command==='revise'?'配置会诊':inCase?'追问':cloud && steps.includes('answer') ? '预览' : '执行'}</button>}
          </div>
        </form>
        <div className="assistant-plan" role="status">{phase || routeError || (command==='prepare'?
          (waiting?'正在识别，可先查看计划并手动指定科室。':'自动分派科室与工具，确认后在本机执行'):command==='manual'||command==='revise'?'本机会诊 · 核对参会科室和脱敏资料后开始':
          inCase?'本例仅在本机处理。查看记录可直接追问，继续分析先确认计划。':problem) || (routing && !attachment && steps.includes('answer') ?
          '自动识别日常对话与文献问题' + (cloud ? ' · 发送前预览' : '') : steps.length ?
          (routing && isJoint(kind,steps) ? '协作任务' : plan ? '本机建议' : '本轮工具') + '　' + steps.map(id => tools[id].label + (cache.current[id] ? '（复用）' : '')).join(' · ')
          : attachment?.study ? '选择单层后可框选测量，也可输入「检查影像质量」。'
          : attachment?.image ? (attachment.roi ? '已框选 · ' + attachment.roi.w + ' × ' + attachment.roi.h +
            ' px。框选分割使用原图和选框，模态识别使用全图。' : '可框选目标进行分割。甲状腺超声另有专用分割工具。') :
            attachment ? '短文档限 6 MiB、12 页、24,000 字。' :
            (scope.collection || scope.source ? '文献范围 · ' + (docs.find(d=>d.id===scope.source)?.title || scope.collection) :
            cloud ? '对话和文献问答发送前均需确认，附件仅在本机处理。' : '请添加脱敏资料，支持 DICOM 多选、NIfTI、PNG、JPG、TIFF 病理图块、文字版 PDF 和 TXT。'))}</div>
      </div>
    </section>
  </div>
}
