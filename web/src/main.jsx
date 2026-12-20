import { useState, useEffect } from 'react'
import { createRoot } from 'react-dom/client'
import { BookOpenText, CircleHelp, ShieldCheck, History, Bot, ArrowLeft } from 'lucide-react'
import Documents from './Documents'
import { Library } from './Knowledge'
import Measure from './Measure'
import Ultrasound from './Ultrasound'
import Reports from './Reports'
import { Modal, Evidence } from './shared'
import { request } from './client'
import { Tasks } from './Tasks'
import Assistant from './Assistant'
import './assistant.css'
import './style.css'
import './documents.css'

const pages = {
  assistant: Assistant, library: Library, documents: Documents,
  ultrasound: Ultrasound, measure: Measure, reports: Reports,
}
function tab() {
  const key = location.hash.slice(1)
  return Object.hasOwn(pages,key) ? key : 'assistant'
}

function App() {
  const [page, setPage] = useState(tab)
  const [visited, setVisited] = useState([page])
  const [health, setHealth] = useState()
  const [id, setId] = useState('')
  const [help, setHelp] = useState(false)
  const [history, setHistory] = useState(false)
  const [resume, setResume] = useState(null)
  const [catalog, setCatalog] = useState(null)
  const [catalogError, setCatalogError] = useState('')
  const [scope, setScope] = useState({ collection: '', source: '' })
  const [imageSearch, setImageSearch] = useState(null)
  const [revision, setRevision] = useState(0)
  const managed = !!health?.managed
  const [follow,setFollow] = useState(null)
  const library = page === 'library' || page === 'documents'
  async function refresh() {
    try {
      const data = await request('/documents')
      setCatalog(data)
      setImageSearch(null)
      setScope((previous) => {
        if (!previous.collection && !previous.source) return previous
        const valid = data.documents.some((d) =>
          (!previous.collection || d.collection === previous.collection) &&
          (!previous.source || d.id === previous.source))
        return valid ? previous : { collection: '', source: '' }
      })
      setCatalogError('')
      setRevision((v) => v + 1)
    } catch (err) {
      setCatalogError(err.message)
    }
  }
  useEffect(() => { if (managed) refresh() }, [managed])
  function narrow(scope, search = null) {
    setImageSearch(search && { ...search, scope })
    setScope(scope)
    location.hash = 'library'
  }

  useEffect(() => {
    const update = () => {
      const next = tab()
      setVisited((p) => (p.includes(next) ? p : [...p, next]))
      setPage(next)
      setId('')
      setHelp(false)
      setHistory(false)
      window.scrollTo(0, 0)
    }
    const check = () =>
      request('/health')
        .then(setHealth)
        .catch(() => setHealth(null))
    check()
    const timer = setInterval(check, 30000)
    window.addEventListener('hashchange', update)
    return () => {
      clearInterval(timer)
      window.removeEventListener('hashchange', update)
    }
  }, [])

  return (
    <>
      <header>
        <div className={'wrap top' + (managed ? ' managed' : '')}>
          <a className="brand" href="#assistant">
            <svg viewBox="0 0 40 40" aria-hidden="true">
              <rect width="40" height="40" rx="12" fill="#087f79" />
              <path
                d="M17 6h6a2 2 0 012 2v7h7a2 2 0 012 2v6a2 2 0 01-2 2h-7v7a2 2 0 01-2 2h-6a2 2 0 01-2-2v-7H8a2 2 0 01-2-2v-6a2 2 0 012-2h7V8a2 2 0 012-2"
                fill="white"
              />
              <path
                d="M5 21h9l3-4 4 8 3-5h11"
                stroke="#087f79"
                strokeWidth="2.3"
                strokeLinejoin="round"
                fill="none"
              />
            </svg>
            MedEvidence
          </a>
          <nav aria-label="工作台">
            <a href="#assistant" aria-current={!library ? 'page' : undefined}><Bot />智能助手</a>
            <a href="#library" aria-current={library ? 'page' : undefined}><BookOpenText />知识库</a>
            <button onClick={() => setHistory(true)}><History />任务历史</button>
          </nav>
          <div className="topTools">
            <span className={'status ' + (health ? 'online' : '')}>
              <i />{health === undefined ? '连接中' : health ? '本地服务在线' : '服务离线'}
            </span>
            <button onClick={() => setHelp(true)} title="使用指南">
              <CircleHelp />
              使用指南
            </button>
          </div>
        </div>
      </header>
      <main className="wrap">
        {library && managed && <div className="resource-tabs segmented">
          <a href="#library" aria-current={page === 'library' ? 'page' : undefined}>知识检索</a>
          <a href="#documents" aria-current={page === 'documents' ? 'page' : undefined}>文献管理</a>
        </div>}
        {!library && page !== 'assistant' &&
          <a className="link return-agent" href="#assistant"><ArrowLeft />返回智能助手</a>}
        {page === 'documents' && !managed && <p className="pad">{health === undefined ? '正在连接…' : '当前服务未启用文献管理。'}</p>}
        {Object.entries(pages).map(
          ([key,Component]) =>
            visited.includes(key) && (key !== 'documents' || managed) && (
              <div key={key} hidden={page !== key}>
                <Component open={setId} connected={!!health} managed={managed} catalog={catalog} refresh={refresh} localModel={health?.model_present}
                  follow={key === 'assistant' ? follow : null} consumeFollow={() => setFollow(null)}
                  inspectImage={data => {setResume({data,temporary:true}); location.hash='ultrasound'}}
                  resume={key === 'ultrasound' ? resume : null} consumeResume={() => setResume(null)}
                  catalogError={catalogError} scope={scope} setScope={setScope} narrow={narrow}
                  imageSearch={key === 'library' && imageSearch?.scope === scope ? imageSearch : null}
                  key={key === 'library' ? revision : key} />
              </div>
            ),
        )}
      </main>
      <footer className="wrap">
        <ShieldCheck />
        {managed ? '默认本地处理，云端问答需逐次确认' : '本地处理'} · 仅供研究演示，不用于临床诊断
      </footer>
      {history && <Tasks close={() => setHistory(false)} open={setId} follow={data => {setHistory(false); setFollow(data); location.hash='assistant'}} resume={version => {
        setHistory(false)
        setResume(version)
        location.hash = 'ultrasound'
      }} />}
      {id && <Evidence id={id} close={() => setId('')} />}
      {help && (
        <Modal title="使用指南" close={() => setHelp(false)}>
          <h3>智能助手</h3>
          <p>输入问题查文献，或添加脱敏图片、短 PDF 和 TXT。选择资料类型，核对工具计划后执行。「更多工具」可打开影像编辑、掩膜测量和两份报告的人工对比。</p>
          <p>未添加附件时，可在「对话设置」切换文献问答模型、限定文献和载入已有会话。多轮文献回答保存在服务端。选择 DeepSeek 后逐轮预览，确认后才发送问题与文献候选。附件只在本机处理。</p>
          <h3>知识库与任务历史</h3>
          <p>在知识库搜索和管理文献。保存任务后可在任务历史回看；助手记录不含附件。需要恢复影像编辑时，请到「超声原图」单独保存。浏览器清理站点数据会删除这些记录。</p>
          <h3>本地环境</h3>
          {managed && <p>在文献管理中导入可信的文字版 PDF。替换和删除的旧文件会移入资料目录的 .versions 文件夹。知识检索的筛选条件只作用于检索页。</p>}
          <p>
            索引文件 · {health?.index_present ? '已找到' : '未检测到'}　模型文件 ·{' '}
            {health?.model_present ? '已找到' : '未检测到'}
          </p>
        </Modal>
      )}
    </>
  )
}

createRoot(document.getElementById('root')).render(<App />)
