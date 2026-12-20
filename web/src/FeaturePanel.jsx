import { useLayoutEffect, useRef } from 'react'
import { ChartNoAxesColumn } from 'lucide-react'
import './features.css'

export function SpotMarkers({image, bright, active}) {
  return bright?.points.map(({x,y}, index) => (
    <g key={index} className="us-spot" fill="none">
      <circle cx={x/image.width*100+'%'} cy={y/image.height*100+'%'} r="8" stroke="#0e2434" strokeWidth="4" />
      <circle cx={x/image.width*100+'%'} cy={y/image.height*100+'%'} r="8" stroke="#ffac55" strokeWidth="2" />
      {index === active && <circle cx={x/image.width*100+'%'} cy={y/image.height*100+'%'}
        r="12" stroke="white" strokeWidth="2" />}
    </g>
  ))
}

function Histogram({gray}) {
  const max = Math.max(...gray.histogram)
  return <div className="us-histogram">
    <div className="us-hist-title">区域内灰度分布<span>中位数 {gray.median}</span></div>
    <svg viewBox="0 0 320 54" preserveAspectRatio="none" role="img" aria-label="区域内灰度直方图，从暗到亮共 32 组">
      {gray.histogram.map((n, i) => {
        const h = 51 * n / max
        return <rect key={i} x={i*10+1} y={53-h} width="8" height={h} rx="1" fill="#11847e">
          <title>灰度 {i*8}–{i*8+7} · {n.toLocaleString()} 像素</title>
        </rect>
      })}
    </svg>
    <div className="us-hist-scale"><span>0 暗</span><span>128</span><span>255 亮</span></div>
  </div>
}

function SpotPreview({image, points, index, next}) {
  const canvas = useRef()
  const point = points[index]
  useLayoutEffect(() => {
    const ctx = canvas.current.getContext('2d')
    ctx.clearRect(0, 0, 64, 64)
    ctx.drawImage(image, 32 - Math.floor(point.x), 32 - Math.floor(point.y))
  }, [point, image])
  return <div className="us-preview-spot">
    <canvas width="64" height="64" ref={canvas} aria-label="候选中心附近的原图像素" />
    <div>
      <strong>白圈位置 · {index+1} / {points.length}</strong>
      <p>面积 {point.area_px} px² · 峰值 {point.peak}</p>
      <p>中心 ({point.x.toFixed(1)}, {point.y.toFixed(1)})</p>
      {points.length > 1 && <button className="link" onClick={next}>下一处</button>}
    </div>
  </div>
}

export function FeaturePanel({result, visible, spots, toggle, image, active, next}) {
  const {height_width_ratio, solidity, gray, edge, bright} = result.features
  const metrics = [
    ['图像高宽比',height_width_ratio.toFixed(3)],
    ['凸包填充率',(solidity*100).toFixed(1)+'%'],
    ['灰度均值',gray.mean.toFixed(1)],
    ['灰度标准差',gray.sd.toFixed(1)],
    ['边界灰度差',edge.mean_abs_difference?.toFixed(1) ?? '—'],
    ['亮点候选', bright ? bright.count.toLocaleString() + ' 处' : '—'],
  ]
  return <section className="card us-features" aria-label="影像特征">
    <div className="row">
      <h2><ChartNoAxesColumn />影像特征</h2>
      {bright?.count > 0 && <button className="link" disabled={!visible} onClick={toggle}>
        {spots ? '隐藏亮点' : '标记亮点'}
      </button>}
    </div>
    <div className="us-feature-body">
      <dl className="us-metrics">
        {metrics.map(([key, value]) => <div key={key}><dt>{key}</dt><dd>{value}</dd></div>)}
      </dl>
      <Histogram gray={gray} />
      {visible && spots && bright?.count > 0 &&
        <>
          <p className="small">橙圈标记候选，白圈对应放大图。颜色不代表风险。</p>
          <SpotPreview image={image} points={bright.points} index={active} next={next} />
        </>}
      {result.touchesEdge && <p className="us-tip">当前区域触及边缘，特征可能受截断影响。</p>}
      <p className="small">{!bright ? '区域太小，未筛选亮点。' :
        bright.count > bright.limit ? '仅标记峰值最高的 ' + bright.limit + ' 处。' : ''}
        亮点随分割范围变化，不能据此判断钙化或分级。</p>
      <details>
        <summary>查看计算方法</summary>
        <p>图像高宽比取所选区域外接框的垂直高度除以水平宽度。凸包填充率为区域面积占凸包面积的比例。两者均受所选轮廓影响。</p>
        <p>灰度来自原图，范围 0–255。沿像素边法线取相隔 5 像素的内外样本，统计灰度差绝对值的均值。
          {edge.samples ? '有效样本 ' + edge.samples.toLocaleString() + ' 对。' : '没有可用样本对。'}</p>
        {bright && <p>亮点阈值取 180 与灰度均值加 2.5 倍标准差向上取整后的较大值，本次为 {bright.threshold}。
          仅保留区域内部 3–100 像素的相连亮区。显示增益、图像缩放及文字标记可能影响结果。</p>}
      </details>
    </div>
  </section>
}
