import assert from 'node:assert/strict'
import { test } from 'node:test'
import { readChatReply } from '../src/api/chatReply.js'
import { readChatDebug } from '../src/api/chatDebug.js'

function byteStream(text, contentType) {
  const bytes = new TextEncoder().encode(text)
  return new Response(new ReadableStream({
    start(controller) {
      for (const byte of bytes) controller.enqueue(Uint8Array.of(byte))
      controller.close()
    },
  }), { headers: contentType ? { 'Content-Type': contentType } : {} })
}

const sse = 'text/event-stream; charset=utf-8'
const frame = (event, body, separator = '\n') =>
  [`event: ${event}`, `data: ${JSON.stringify(body)}`, '', ''].join(separator)

test('normal UTF-8 replies can discuss 401, authentication and API keys', async () => {
  const reply = '【401号房】有人谈到鉴权、API Key 和 unauthorized。\n\n[出错了:举例] 后面还有正文。'
  const response = byteStream(reply)
  const signal = new AbortController().signal
  let received = ''
  await readChatReply(response, { signal, onText: (text) => { received += text } })
  assert.equal(received, reply)
  assert.equal(response.body.locked, false)
})

test('HTTP errors and explicit legacy error frames have structured terminal states', async () => {
  const signal = new AbortController().signal
  let received = ''
  const onText = (text) => { received += text }
  await assert.rejects(readChatReply(new Response(null, { status: 403 }), { signal, onText }),
    { keyRejected: true })
  await assert.rejects(readChatReply(new Response(null, { status: 500 }), { signal, onText }),
    { keyRejected: false })
  const response = byteStream('部分回复\n\n[出错了:Error code: 401 - {"message":"invalid API key"}]')
  await assert.rejects(readChatReply(response, { signal, onText }), { keyRejected: true })
  assert.equal(received, '部分回复')
  assert.equal(response.body.locked, false)
})

test('stopping generation cancels the reader and preserves already displayed text', async () => {
  const abort = new AbortController()
  let cancelled = false
  const body = new ReadableStream({
    start(controller) {
      controller.enqueue(new TextEncoder().encode('部分回复'))
    },
    cancel() { cancelled = true },
  })
  let received = ''
  const result = readChatReply(new Response(body), {
    signal: abort.signal,
    onText(text) {
      received += text
      abort.abort()
    },
  })
  await assert.rejects(result, { name: 'AbortError' })
  assert.equal(received, '部分回复')
  assert.equal(cancelled, true)
  assert.equal(body.locked, false)
})

test('SSE handles UTF-8, CRLF and event framing byte by byte', async () => {
  const normal = '【401号房】\n\n[出错了:这只是正文]'
  const body = ': 心跳\r\n\r\n' + frame('delta', { text: normal }, '\r\n') +
    'event: delta\ndata: {"text":\ndata: "下一段"}\n\n' + frame('done', { status: 'complete' })
  const response = byteStream(body, sse)
  let received = ''
  await readChatReply(response, {
    signal: new AbortController().signal, onText: (content) => { received += content },
  })
  assert.equal(received, normal + '下一段')
  assert.equal(response.body.locked, false)
})

test('SSE exposes typed errors and preserves partial content without treating truncation as success', async () => {
  const signal = new AbortController().signal
  let received = ''
  const onText = (text) => { received += text }
  const prefix = frame('delta', { text: '部分回复' })
  const error = { code: 'UPSTREAM_TIMEOUT', message: '模型超时', retryable: true }
  await assert.rejects(readChatReply(
    byteStream(prefix + frame('error', error) + frame('done', { status: 'failed' }), sse),
    { signal, onText },
  ), { ...error, keyRejected: false })
  assert.equal(received, '部分回复')
  await assert.rejects(readChatReply(byteStream(prefix, sse), { signal, onText }),
    { code: 'INCOMPLETE_STREAM', retryable: true })
  await assert.rejects(readChatReply(byteStream(prefix + 'event: delta\ndata: bad\n\n', sse), { signal, onText }),
    { code: 'INVALID_STREAM' })
})

test('HTTP Key feedback uses structured codes and preserves the service error message', async () => {
  const options = { signal: new AbortController().signal, onText: () => assert.fail('no deltas') }
  await assert.rejects(readChatReply(Response.json({
    detail: { code: 'API_KEY_REJECTED', message: '密钥已被模型拒绝', retryable: false },
  }, { status: 401 }), options), { message: '密钥已被模型拒绝', status: 401, keyRejected: true })
  await assert.rejects(readChatReply(Response.json({
    detail: { code: 'UNAUTHORIZED', message: '登录失效', retryable: false },
  }, { status: 401 }), options), { message: '登录失效', status: 401, keyRejected: false })
})

test('SSE cancellation and terminal events release open readers', async () => {
  for (const stop of ['abort', 'done']) {
    const abort = new AbortController()
    let cancelled = 0
    const response = new Response(new ReadableStream({
      start(controller) {
        controller.enqueue(new TextEncoder().encode(frame('delta', { text: '部分' }) +
          (stop === 'done' ? frame('done', { status: 'complete' }) : '')))
      },
      cancel() { cancelled++ },
    }), { headers: { 'Content-Type': sse } })
    const completion = readChatReply(response, {
      signal: abort.signal,
      onText(text) {
        assert.equal(text, '部分')
        if (stop === 'abort') abort.abort()
      },
    })
    if (stop === 'abort') await assert.rejects(completion, { name: 'AbortError' })
    else await completion
    assert.equal(cancelled, 1)
    assert.equal(response.body.locked, false)
  }
})

test('memory debug prose comes from the particular request and RAG hits are retained', () => {
  const before = { ragQuery: '发送时的新话', memoryFacts: [{ id: '1', text: '发出时的记忆' }] }
  const header = Buffer.from(JSON.stringify({
    query: '', hits: [{ text: '知识片段' }],
    memory_inject: { mode: 'full', selected: [{ id: '1', pick: 'all' }, { id: 'unknown' }] },
  }), 'utf8').toString('base64')
  const debug = readChatDebug(header, before)
  assert.equal(debug.query, '')
  assert.equal(debug.sentQuery, before.ragQuery)
  assert.equal(debug.hits[0].text, '知识片段')
  assert.equal(debug.memory_inject.selected[0].text, '发出时的记忆')
  assert.equal(debug.memory_inject.selected[1].text, undefined)
})
