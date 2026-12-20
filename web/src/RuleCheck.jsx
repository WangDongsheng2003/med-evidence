import { useEffect, useState } from 'react'
import { Download, ExternalLink } from 'lucide-react'
import { request } from './client'
import { countFeatures, example, fields, guideline, matchPassage, references } from './tirads'
import './rules.css'

function Sources({ doc, open }) {
  const [links, setLinks] = useState([])
  useEffect(() => {
    if (!doc) return
    let active = true
    Promise.all(references.map(async ref => {
      try {
        const data = await request('/documents/' + encodeURIComponent(doc) + '/chunks?page=' + ref.page)
        const id = matchPassage(data.chunks, ref)
        if (id) return { ...ref, id }
      } catch { /* Local source may have been removed. */ }
    })).then(rows => { if (active) setLinks(rows.filter(Boolean)) })
    return () => { active = false }
  }, [doc])

  return <div className="rc-sources">
    <strong>核对依据 · 2020 版中国指南</strong>
    {links.map(ref => <button key={ref.page} className="link" onClick={() => open(ref.id)}>
      本地第 {ref.page} 页 · {ref.label}
    </button>)}
    <a className="link" href={guideline.url} target="_blank" rel="noreferrer">
      期刊原文 · 表 1 <ExternalLink />
    </a>
  </div>
}

const note = '仅演示普通结节计数规则，未结合其他临床信息，不用于诊断。'

function download(result, demo) {
  const record = { guideline, mode: demo ? 'example' : 'manual', scope: 'ordinary', ...result, note }
  const link = document.createElement('a')
  const url = URL.createObjectURL(new Blob([JSON.stringify(record, null, 2)], {type:'application/json'}))
  link.href = url
  link.download = 'c-tirads-2020-' + record.mode + '.json'
  link.click()
  setTimeout(() => URL.revokeObjectURL(url), 1000)
}

function Summary({ result, demo, input }) {
  const remaining = fields.filter(([key]) => !input[key]).length
  if (!result) return <div className="rc-status" role="status">
    <strong>暂不计分</strong>
    <p>{input.scope === 'ordinary' ? '还有 ' + remaining + ' 项待确认。无法判断时请保留「待确认」。'
      : input.scope ? '当前情况不适用普通计数，请结合指南人工复核。' : '请先确认计数法是否适用。'}</p>
  </div>

  return <>
    <div className="rc-status rc-complete" role="status">
      <strong>{demo ? '虚构示例' : '人工输入'} · {result.total} 分</strong>
      <h2>C-TIRADS {result.category}</h2>
    </div>
    <dl>{result.items.map(item =>
      <div key={item.key}><dt>{item.label}</dt><dd>{item.points > 0 ? '+1' : item.points}</dd></div>
    )}</dl>
    {result.items.some(item => item.suppressed) &&
      <p className="rc-explain">两者并存，微钙化计 +1 分，彗星尾不再减分。</p>}
    <button className="link" onClick={() => download(result, demo)}>
      <Download />导出{demo ? '示例' : '核对'}明细
    </button>
  </>
}

export default function RuleCheck({ catalog, open, visible }) {
  const [manual, setManual] = useState({})
  const [sample, setSample] = useState(null)
  if (!visible) return null
  const input = sample || manual
  const update = sample ? setSample : setManual
  const doc = catalog?.documents.find(d => d.doi?.trim().toLowerCase() === guideline.doi)?.id
  return <section className="card rc" aria-label="C-TIRADS 规则核对">
    <div className="rc-form">
      <div className="rc-head">
        <h2>C-TIRADS 计数核对</h2>
        <button className="secondary" onClick={() => setSample(sample ? null : example)}>
          {sample ? '退出示例' : '试用示例'}
        </button>
      </div>
      {sample ? <p className="rc-explain">虚构示例 · 可修改选项观察分值变化。退出后恢复手动填写的内容。</p>
        : <p>仅根据手动选项计算，不读取图片、轮廓或亮点。更换或移除图片会清空选项。</p>}
      <label className="rc-scope">适用情况
        <select value={input.scope || ''} onChange={e => update({scope: e.target.value})}>
          <option value="">待确认</option>
          <option value="ordinary">已确认适用普通结节计数法</option>
          <option value="special">特殊情形或资料不足</option>
          <option value="outside">无结节或已由活检证实恶性</option>
        </select>
      </label>
      <p>遇到囊性结节、海绵状结节、声影遮挡或可疑淋巴结等情况，请先查阅特殊规则。</p>
      {input.scope === 'ordinary' && fields.map(([key, title, hint]) =>
        <div key={key} className="rc-item">
          <div><strong>{title}</strong><p>{hint}</p></div>
          <div className="rc-choices" role="group" aria-label={title}>
            {[['', '待确认'], ['yes', '是'], ['no', '否']].map(([value, label]) =>
              <button key={value} aria-pressed={(input[key] || '') === value}
                onClick={() => update({...input, [key]: value})}>{label}</button>)}
          </div>
        </div>)}
    </div>
    <div className="rc-summary">
      <Summary result={countFeatures(input)} demo={!!sample} input={input} />
      <Sources key={doc} doc={doc} open={open} />
      <p>{note}</p>
      {!sample && input.scope && <button className="link" onClick={() => setManual({})}>清空核对选项</button>}
    </div>
  </section>
}
