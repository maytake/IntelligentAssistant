import request from '@/utils/request'
import { getToken } from '@/utils/auth'

export async function chatRequest(url, method = 'get', data) {
  const result = await request({ url: '/api/ai/' + url, method, data })
  if (result.code !== 200) throw new Error(result.message)
  return result.data
}

export async function streamChatAPI(data, onEvent, controller) {
  const baseURL = import.meta.env.VITE_API_BASE_URL || ''
  const token = getToken()
  // 流式接口整体超时（Agent 调用多轮工具，给足 120s）
  const timer = setTimeout(() => controller.abort(), 120000)
  try {
    const res = await fetch(`${baseURL}/api/ai/chat/stream`, {
      method: 'post',
      headers: {
        'Content-Type': 'application/json',
        Accept: 'text/event-stream',
        Authorization: `Bearer ${token}`
      },
      body: JSON.stringify(data),
      signal: controller.signal
    })
    if (res.status === 401) {
      throw new Error('token过期，请重新登录')
    }
    if (!res.ok || !res.body) {
      throw new Error((await res.json()).message || '流式接口请求失败')
    }
    const contentType = res.headers.get('content-type') || ''
    if (!contentType.includes('text/event-stream')) {
      throw new Error('流式接口返回的不是事件流格式')
    }
    const reader = res.body.getReader()
    const decoder = new TextDecoder('utf-8')
    let buffer = ''

    while (true) {
      const { done, value } = await reader.read()
      if (done) break
      buffer += decoder.decode(value, { stream: true })

      const chunks = buffer.split('\n\n')
      buffer = chunks.pop()
      for (const chunk of chunks) {
        const line = chunk
          .split('\n')
          .map((item) => item.trim())
          .find((item) => item.startsWith('data:'))
        if (!line) continue
        const payload = line.slice(5).trim()
        if (!payload || payload === '[DONE]') continue
        const event = JSON.parse(payload)
        onEvent(event)
        if (event.type === 'error') throw new Error(event.message)
        if (['done', 'reload'].includes(event.type)) return
      }
    }
    throw new Error('连接中断，请核对历史消息')
  } finally {
    clearTimeout(timer)
  }
}
