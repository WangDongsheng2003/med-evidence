import { useState, useEffect } from 'react'
import { createRoot } from 'react-dom/client'
import { ScanLine, MessagesSquare, BookOpenText, CircleHelp, ShieldCheck, Files, ClipboardList, ImagePlus, History, Bot } from 'lucide-react'
import Documents from './Documents'
import Benchmark from './Benchmark'
import { Chat, Library } from './Knowledge'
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

const pages = [
  ['assistant', '助手', Bot, Assistant],
  ['measure', '影像测量', ScanLine, Measure],
  ['ultrasound', '超声原图', ImagePlus, Ultrasound],
  ['reports', '报告工具', ClipboardList, Reports],
  ['chat', '智能问答', MessagesSquare, Chat],
  ['library', '知识检索', BookOpenText, Library],
  ['documents', '文献管理', Files, Documents],
  ['benchmark', '评测', ShieldCheck, Benchmark],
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
  const [history, setHistory] = useState(false)
  const [resume, setResume] = useState(null)
  const [catalog, setCatalog] = useState(null)
  const [catalogError, setCatalogError] = useState('')
  const [scope, setScope] = useState({ collection: '', source: '' })
  const [imageSearch, setImageSearch] = useState(null)
  const [revision, setRevision] = useState(0)
  const managed = !!health?.managed
  const enabled = pages.filter(([key]) => key === 'benchmark' ? health?.benchmark : key !== 'documents' || managed)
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
            {enabled.map(([key, label, Icon]) => (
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
            <button onClick={() => setHistory(true)} title="任务历史">
              <History />任务历史
            </button>
            <button onClick={() => setHelp(true)} title="使用指南">
              <CircleHelp />
              使用指南
            </button>
          </div>
        </div>
      </header>
      <main className="wrap">
        {page === 'benchmark' && !health?.benchmark && <p className="pad">{health === undefined ? '正在连接…' : '当前服务未加载评测报告。'}</p>}
        {page === 'documents' && !managed && <p className="pad">{health === undefined ? '正在连接…' : '当前服务未启用文献管理。'}</p>}
        {enabled.map(
          ([key, , , Component]) =>
            visited.includes(key) && (
              <div key={key} hidden={page !== key}>
                <Component open={setId} managed={managed} catalog={catalog} refresh={refresh} localModel={health?.model_present}
                  inspectImage={data => {setResume({data,temporary:true}); location.hash='ultrasound'}}
                  resume={key === 'ultrasound' ? resume : null} consumeResume={() => setResume(null)}
                  catalogError={catalogError} scope={scope} setScope={setScope} narrow={narrow}
                  imageSearch={key === 'library' && imageSearch?.scope === scope ? imageSearch : null}
                  key={key === 'library' || key === 'benchmark' ? revision : key} />
              </div>
            ),
        )}
      </main>
      <footer className="wrap">
        <ShieldCheck />
        {managed ? '默认本地处理，云端问答需逐次确认' : '本地处理'} · 仅供研究演示，不用于临床诊断
      </footer>
      {history && <Tasks close={() => setHistory(false)} open={setId} resume={version => {
        setHistory(false)
        setResume(version)
        location.hash = 'ultrasound'
      }} />}
      {id && <Evidence id={id} close={() => setId('')} />}
      {help && (
        <Modal title="使用指南" close={() => setHelp(false)}>
          <h3>智能助手</h3>
          <p>点「助手」直接向本地知识库提问，或添加脱敏资料，核对资料类型与计划后执行。通用图片用于看图。只有选择甲状腺超声时才能调用专科分割和测量。工具结果需人工复核。</p>
          <h3>任务历史</h3>
          <p>在智能问答、知识检索或超声原图点「保存任务」。从右上方「任务历史」回看回答、核对引用或继续编辑影像。记录仅留在当前浏览器和站点，清理站点数据会丢失，请单独备份重要资料。</p>
          <h3>影像测量</h3>
          <p>
            选择或拖入单通道、8 位灰度
            PNG，黑色为背景，白色为前景。预览中以青色标出前景，拖动可平移，点击百分比可复位。仅使用合成资料。
          </p>
          <p>请按源图像核对尺寸。行、列间距都填入后才换算面积。点击「查阅手册依据」核对当前规则。</p>
          <h3>超声原图</h3>
          <p>「图像预览」旁的「看图提问」使用独立的本机视觉服务。框选后仅发送框内缩略图。发送前可检查画面、选择是否叠加分割轮廓和参考本地文献。模型回答不会自动写入草稿。</p>
          <p>「一键分析」可直接分割、测量和提取特征。已有掩膜会自动复用。需要查资料时，展开「自定义任务」，选择检索后到「知识检索」查看结果。</p>
          <p>选择脱敏 PNG 或 JPG，在同一画面点两下量距。默认只显示像素。仅在确认图像等比例且参考线的实际长度已知时使用标定。关闭或刷新页面会清空未保存的图片和标记。</p>
          <p>点击「框选区域」并在图上拖出矩形。保留少量周边，点击「自动分割」，向本机提交选区灰度缩略图和原图尺寸。未框选时使用整张图。</p>
          <p>拖动阈值，点击「查看原图」对照轮廓。用「补画」或「擦除」修正，再次点击同一工具退出。「撤销修正」只撤销画笔操作。下载的黑白掩膜与原图等大，可供「影像测量」使用。未安装模型时也能导入已有掩膜修正。</p>
          <h3>候选区域自动测量</h3>
          <p>分割或导入掩膜后，图片下方会自动测量最大连通区域。多块前景可点击「点选区域」切换。黄色实线和粉色虚线表示通过重心的长、短径。修正轮廓后结果会更新。只在已知可靠比例时标定毫米，点击「导出数据」保存当前读数。</p>
          <h3>影像特征</h3>
          <p>查看所选区域的形状、内部灰度分布和边界灰度差。点击「标记亮点」后，白圈对应下方的原图局部预览。亮点只供核对，不能自动判定钙化。特征和计算方法随自动测量数据一起导出。</p>
          <h3>报告工具</h3>
          <p>粘贴脱敏中文报告或导入文字版 PDF、TXT，每行保留一个结节。可核对位置、尺寸、成分、回声、边界和形态是否提取完整。复查时请逐条确认两次记录是否对应。刷新后清空，导出文件包含原文。</p>
          <h3>智能问答与知识检索</h3>
          {managed && <p>在问答页单独选择知识库或文献。选择 DeepSeek 时，先核对实际问题和片段，再决定是否发送。请勿输入隐私资料。刷新页面可清除密钥。</p>}
          <p>
            单次问答不带历史。多轮模式下可按会话名载入最近 20
            轮记录。点击引用编号即可核对原文。知识检索不需要生成模型。
          </p>
          <h3>本地环境</h3>
          {managed && <p>在文献管理中导入可信的文字版 PDF。替换和删除的旧文件会移入资料目录的 .versions 文件夹。知识检索的筛选条件只作用于检索页。</p>}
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
