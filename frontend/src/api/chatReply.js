import { readApiError } from './client.js'

const legacyErrorPrefix = '\n\n[出错了:'

export class ReplyError extends Error {
  constructor(message, { code, retryable, status } = {}) {
    super(message)
    this.code = code
    this.retryable = retryable
    this.status = status
    this.keyRejected = code === 'API_KEY_REJECTED' || (!code && (status === 401 || status === 403))
  }
}

function textParser(onText) {
  let tail = ''
  return {
    receive(text) {
      tail += text
      const markerAt = tail.lastIndexOf(legacyErrorPrefix)
      if (markerAt >= 0) {
        if (markerAt > 0) onText(tail.slice(0, markerAt))
        tail = tail.slice(markerAt)
        return
      }
      let keep = Math.min(tail.length, legacyErrorPrefix.length - 1)
      while (keep > 0 && !legacyErrorPrefix.startsWith(tail.slice(-keep))) keep--
      const end = tail.length - keep
      if (end > 0) onText(tail.slice(0, end))
      tail = tail.slice(end)
    },
    finish() {
      if (tail.startsWith(legacyErrorPrefix) && tail.trimEnd().endsWith(']')) {
        const details = tail.slice(legacyErrorPrefix.length).trimEnd().slice(0, -1)
        if (/^Error code:\s*(401|403)\b/i.test(details.trim())) {
          throw new ReplyError('模型拒绝了当前 API key。', { code: 'API_KEY_REJECTED' })
        }
        throw new ReplyError('模型生成失败，请重试。')
      }
      if (tail) onText(tail)
    },
  }
}

function sseParser(onText) {
  let event = ''
  let data = []
  let buffer = ''
  let failure
  let terminal = false

  function invalidFrame() {
    return new ReplyError('回复事件格式有误，请重试。', { code: 'INVALID_STREAM', retryable: true })
  }

  function dispatch() {
    if (event === 'delta' || event === 'error' || event === 'done') {
      let payload
      try {
        payload = JSON.parse(data.join('\n'))
      } catch {
        throw invalidFrame()
      }
      if (event === 'delta') {
        if (typeof payload?.text !== 'string' || failure) throw invalidFrame()
        if (payload.text) onText(payload.text)
      } else if (event === 'error') {
        if (typeof payload?.code !== 'string' || typeof payload.message !== 'string' ||
            typeof payload.retryable !== 'boolean' || failure) throw invalidFrame()
        failure = new ReplyError(payload.message, payload)
      } else {
        if (payload?.status !== 'complete' && payload?.status !== 'failed') throw invalidFrame()
        terminal = true
        if (failure) throw failure
        if (payload.status === 'failed') throw new ReplyError('模型生成失败，请重试。')
      }
    }
    event = ''
    data = []
  }

  return {
    receive(text, eof = false) {
      buffer += text
      while (!terminal) {
        const newline = /\r\n|\r|\n/.exec(buffer)
        if (!newline) break
        const end = newline.index + newline[0].length
        if (!eof && newline[0] === '\r' && end === buffer.length) break
        const line = buffer.slice(0, newline.index)
        buffer = buffer.slice(end)
        if (!line) dispatch()
        else if (line.startsWith('event:')) event = line.slice(6).replace(/^ /, '')
        else if (line.startsWith('data:')) data.push(line.slice(5).replace(/^ /, ''))
      }
      return terminal
    },
    finish() {
      if (!terminal) {
        throw failure || new ReplyError('回复流提前结束，未收到完成信号。', {
          code: 'INCOMPLETE_STREAM', retryable: true,
        })
      }
    },
  }
}

export async function readChatReply(response, { signal, onText }) {
  if (signal.aborted) {
    void response.body?.cancel().catch(() => {})
    signal.throwIfAborted()
  }
  if (!response.ok) {
    const error = await readApiError(response)
    signal.throwIfAborted()
    throw new ReplyError(error.message, error)
  }
  if (!response.body) throw new ReplyError('服务器没有返回回复流。')

  const contentType = response.headers.get('Content-Type')?.split(';')[0].trim().toLowerCase()
  if (contentType && contentType !== 'text/event-stream' && contentType !== 'text/plain') {
    void response.body.cancel().catch(() => {})
    throw new ReplyError('服务器返回了无法识别的回复格式。')
  }
  const parser = contentType === 'text/event-stream' ? sseParser(onText) : textParser(onText)
  const reader = response.body.getReader()
  const decoder = new TextDecoder()
  let cancellation
  const cancel = () => { cancellation ||= reader.cancel().catch(() => {}) }
  signal.addEventListener('abort', cancel, { once: true })
  try {
    while (true) {
      const { value, done } = await reader.read()
      signal.throwIfAborted()
      if (done) {
        parser.receive(decoder.decode(), true)
        break
      }
      if (parser.receive(decoder.decode(value, { stream: true }))) break
    }
    signal.throwIfAborted()
    parser.finish()
  } finally {
    signal.removeEventListener('abort', cancel)
    cancel()
    await cancellation
    reader.releaseLock()
  }
}

