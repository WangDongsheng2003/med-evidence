export async function streamQA(body, key, signal, update) {
  const headers = { 'Content-Type': 'application/json', 'X-Med-Evidence': 'local' }
  if (body.provider === 'deepseek' && body.confirmation) headers['X-DeepSeek-Key'] = key
  const response = await fetch('/qa/stream', {
    method: 'POST', headers, body: JSON.stringify(body), signal, redirect: 'error', mode: 'same-origin',
  })
  if (!response.ok || !response.headers.get('content-type')?.startsWith('text/event-stream'))
    throw new Error('问答服务不可用，请检查问题、会话名和文献范围。')
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader()
  let pending = ''
  try {
    for (;;) {
      const { done, value } = await reader.read()
      if (done) throw new Error('回答中途断开，请重新载入会话。')
      const frames = (pending + value).replaceAll('\r\n', '\n').split('\n\n')
      pending = frames.pop()
      for (const frame of frames) {
        const [event, line] = frame.split('\n')
        const data = JSON.parse(line.slice(6))
        if (event === 'event: error') throw new Error(data.text)
        if (event === 'event: done') return data
        update(event.slice(7), data.text)
      }
    }
  } finally {
    await reader.cancel().catch(() => {})
  }
}

export async function request(path, body, method, signal) {
  const options =
    body instanceof FormData
      ? { method: 'POST', body }
      : body
        ? { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) }
        : {}
  if (method) {
    options.method = method
    options.headers = { ...options.headers, 'X-Med-Evidence': 'local' }
  }
  if (signal) Object.assign(options, {signal, mode: 'same-origin', redirect: 'error'})
  const response = await fetch(path, options).catch(() => {
    throw new Error('无法连接本地服务，请检查服务是否正在运行。')
  })
  const data = await response.json().catch(() => null)
  if (!response.ok && !data?.measurement) {
    const message = typeof data?.detail === 'string' ? data.detail : data?.answer
    throw new Error(
      message ||
        (response.status === 422 ? '请检查输入格式和取值范围。' : '请求失败 · HTTP ' + response.status),
    )
  }
  return data
}

export function inputError({ height, width, row_mm, col_mm }) {
  if ([height, width].some((x) => !Number.isSafeInteger(Number(x)) || Number(x) <= 0))
    return '源图像的高和宽必须是正整数。'
  if (!row_mm && !col_mm) return ''
  if (!row_mm || !col_mm) return '请同时填写行、列间距，或将两项都留空。'
  if ([row_mm, col_mm].some((x) => !Number.isFinite(Number(x)) || Number(x) <= 0))
    return '像素间距必须是正数。'
  return ''
}

export function measurementForm(file, fields, explain) {
  const form = new FormData()
  form.set('mask', file)
  for (const [key, value] of Object.entries(fields)) if (value !== '') form.set(key, value)
  form.set('explain', String(explain))
  return form
}

export function historyTurn(turn) {
  return {
    ...turn,
    citations: turn.evidence_ids.map((evidence_id, i) => ({
      evidence_id,
      id: turn.citation_ids[i],
    })),
  }
}
