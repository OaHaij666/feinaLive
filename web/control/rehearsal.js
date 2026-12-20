import { $ } from '/shared/net.js'
import { action } from './common.js'

async function generate(body, signal, streaming) {
  const res = await fetch(
    streaming ? '/api/generate/stream' : '/api/generate',
    {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
      signal,
    },
  )
  if (!res.ok) throw Error((await res.json()).error || '生成失败')
  if (!streaming) {
    const reply = await res.json()
    $('answer').textContent = reply.text
    return reply.calls || []
  }
  const reader = res.body.pipeThrough(new TextDecoderStream()).getReader()
  let pending = ''
  try {
    while (true) {
      const { done, value } = await reader.read()
      if (done) throw Error('生成中断，请重新生成')
      const lines = (pending + value).split('\n')
      pending = lines.pop()
      for (const line of lines) {
        const event = JSON.parse(line)
        if (event.error) throw Error(event.error)
        if (event.done) return event.calls
        $('answer').append(event.delta)
        $('answer').scrollTop = $('answer').scrollHeight
      }
    }
  } finally {
    await reader.cancel().catch(() => {})
  }
}

export function setupRehearsal() {
  let request
  $('cancelGeneration').onclick = () => request?.abort()
  $('generate').onclick = action(async () => {
    const text = $('question').value.trim()
    if (!text) throw Error('请输入测试内容')
    const tool = $('proposalTool').value
    const status = $('generationStatus')
    $('answer').replaceChildren()
    $('proposals').replaceChildren()
    $('transfer').hidden = true
    $('generate').disabled = true
    status.hidden = $('cancelGeneration').hidden = false
    status.textContent = '正在生成…'
    request = new AbortController()
    try {
      const calls = await generate(
        { text, tools: tool ? [tool] : [] },
        request.signal,
        $('streaming').checked,
      )
      request.signal.throwIfAborted()
      if (calls.length)
        $('proposals').textContent = JSON.stringify(calls, null, 2)
      status.textContent = calls.length ? '工具提议 · 尚未执行' : '生成完成'
      $('transfer').hidden = !$('answer').textContent.trim() || calls.length > 0
    } catch (error) {
      status.textContent = request.signal.aborted ? '已取消生成' : '生成未完成'
      if (!request.signal.aborted) throw error
    } finally {
      request = null
      $('generate').disabled = false
      $('cancelGeneration').hidden = true
    }
  })
}
