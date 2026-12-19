import { useState, useEffect } from 'react'
import { createRoot } from 'react-dom/client'
import { ScanLine, MessagesSquare, BookOpenText, CircleHelp, ShieldCheck } from 'lucide-react'
import { Chat, Library } from './Knowledge'
import Measure from './Measure'
import { Modal, Evidence } from './shared'
import { request } from './client'
import './style.css'

const pages = [
  ['measure', '影像测量', ScanLine, Measure],
  ['chat', '智能问答', MessagesSquare, Chat],
  ['library', '知识检索', BookOpenText, Library],
]
function tab() {
  const key = location.hash.slice(1)
  return pages.some((p) => p[0] === key) ? key : 'measure'
}

function App() {
  const [page, setPage] = useState(tab)
  const [visited, setVisited] = useState([page])
  const [health, setHealth] = useState()
  const [id, setId] = useState('')
  const [help, setHelp] = useState(false)

  useEffect(() => {
    const update = () => {
      const next = tab()
      setVisited((p) => (p.includes(next) ? p : [...p, next]))
      setPage(next)
      setId('')
      setHelp(false)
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
        <div className="wrap top">
          <a className="brand" href="#measure">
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
          <nav>
            {pages.map(([key, label, Icon]) => (
              <a href={'#' + key} key={key} aria-current={page === key ? 'page' : undefined}>
                <Icon />
                {label}
              </a>
            ))}
          </nav>
          <div className="topTools">
            <span className={'status ' + (health ? 'online' : '')}>
              <i />
              {health === undefined ? '连接中' : health ? '本地服务在线' : '服务离线'}
            </span>
            <button onClick={() => setHelp(true)} title="使用指南">
              <CircleHelp />
              使用指南
            </button>
          </div>
        </div>
      </header>
      <main className="wrap">
        {pages.map(
          ([key, , , Component]) =>
            visited.includes(key) && (
              <div key={key} hidden={page !== key}>
                <Component open={setId} />
              </div>
            ),
        )}
      </main>
      <footer className="wrap">
        <ShieldCheck />
        本地处理 · 仅供研究演示，不用于临床诊断
      </footer>
      {id && <Evidence id={id} close={() => setId('')} />}
      {help && (
        <Modal title="使用指南" close={() => setHelp(false)}>
          <h3>影像测量</h3>
          <p>
            选择或拖入单通道、8 位灰度
            PNG，黑色为背景，白色为前景。预览中以青色标出前景，拖动可平移，点击百分比可复位。仅使用合成资料。
          </p>
          <p>请按源图像核对尺寸。行、列间距都填入后才换算面积。点击「查阅手册依据」核对当前规则。</p>
          <h3>智能问答与知识检索</h3>
          <p>
            单次问答不带历史。多轮模式下可按会话名载入最近 20
            轮记录。点击引用编号即可核对原文。知识检索不需要生成模型。
          </p>
          <h3>本地环境</h3>
          <p>
            索引文件 · {health?.index_present ? '已找到' : '未检测到'}　模型文件 ·{' '}
            {health?.model_present ? '已找到' : '未检测到'}
          </p>
          <a href="/docs" target="_blank" rel="noreferrer" className="link">
            查看 API 文档 ↗
          </a>
        </Modal>
      )}
    </>
  )
}

createRoot(document.getElementById('root')).render(<App />)
