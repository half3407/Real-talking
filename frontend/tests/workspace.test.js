import assert from 'node:assert/strict'
import { test } from 'node:test'
import { readChatReply } from '../src/api/chatReply.js'
import { useAuth } from '../src/composables/useAuth.js'
import { useConversations } from '../src/composables/useConversations.js'
import { useMemory } from '../src/composables/useMemory.js'
import { isContextMessage, usePersonaReply } from '../src/composables/usePersonaReply.js'
import { useProfile } from '../src/composables/useProfile.js'
import { useWorkspaceSync } from '../src/composables/useWorkspaceSync.js'
import { openWorkspaceStorage, workspaceKey } from '../src/repos/localWorkspaceRepo.js'
import { restoreQueue } from '../src/repos/workspaceQueue.js'

const account = (id) => ({ id, username: id, display_name: `name-${id}` })
const journal = (content) => ({ role: 'user', content })
const conversation = (id) => ({
  id, title: id, createdAt: 1, updatedAt: 1, messages: [journal(id)],
})
const memory = (items = [], enabled = false) => ({ memory_enabled: enabled, items })
const json = (data, status = 200) => Response.json(data, { status })
const versioned = (revision, data) => Response.json({ ...data, workspace_revision: revision }, {
  headers: { ETag: `"${revision}"` },
})
const snapshot = (revision, conversations = [], memories = memory()) =>
  versioned(revision, { conversations, memory: memories })
const baseOf = (options) => JSON.parse(options.headers['If-Match'])
const ack = (options, data = {}) => versioned(Number(baseOf(options)) + 1, {
  ...data, mutation_id: options.headers['Idempotency-Key'],
})
const tick = () => new Promise((resolve) => setImmediate(resolve))

function fakeStorage(initial = {}) {
  const entries = new Map(Object.entries(initial))
  return {
    get length() { return entries.size },
    key: (index) => [...entries.keys()][index] ?? null,
    getItem: (key) => entries.get(key) ?? null,
    setItem: (key, val) => entries.set(key, String(val)),
    removeItem: (key) => entries.delete(key),
  }
}

function deferred() {
  let resolve
  const promise = new Promise((done) => { resolve = done })
  return { promise, resolve }
}

test('failed memory extraction retries the same segment and caches a successful empty result', async () => {
  globalThis.localStorage = fakeStorage()
  let attempts = 0
  globalThis.fetch = async () => {
    attempts++
    return attempts === 1
      ? json({ detail: { code: 'UPSTREAM_UNAVAILABLE', message: '记忆提取暂不可用，请重试。', retryable: true } }, 502)
      : json({ ok: true, proposed: [], dropped: [], extract_note: '模型返回 0 项' })
  }
  const workspace = useWorkspaceSync()
  workspace.select(null)
  const memories = useMemory(workspace, {
    getApiKey: () => 'fixture', getModel: () => 'fixture', getUserText: () => '同一段用户原文',
  })
  memories.memoryEnabled.value = true
  assert.equal((await memories.proposeMemoriesFromSegment({ silent: true })).ok, false)
  assert.deepEqual(await memories.proposeMemoriesFromSegment({ silent: true }), { ok: true, proposed_n: 0 })
  assert.equal((await memories.proposeMemoriesFromSegment({ silent: true })).reason, 'already_proposed')
  assert.equal(attempts, 2)
})

test('offline journal snapshots fit the quota and replay the attempted request unchanged after refresh', async (t) => {
  const previousSessionStorage = Object.getOwnPropertyDescriptor(globalThis, 'sessionStorage')
  Object.defineProperty(globalThis, 'sessionStorage', { configurable: true, value: fakeStorage() })
  t.after(() => {
    if (previousSessionStorage) Object.defineProperty(globalThis, 'sessionStorage', previousSessionStorage)
    else delete globalThis.sessionStorage
  })
  const storage = fakeStorage()
  const saveItem = storage.setItem
  const quota = 5 * 1024 * 1024
  storage.setItem = (key, value) => {
    const keys = Array.from({ length: storage.length }, (_, index) => storage.key(index))
    const otherBytes = keys.filter((item) => item !== key)
      .reduce((size, item) => size + 2 * (item.length + storage.getItem(item).length), 0)
    if (otherBytes + 2 * (key.length + value.length) > quota) throw new Error('quota')
    saveItem(key, value)
  }
  globalThis.localStorage = storage
  const durableSnapshot = () => {
    const accountKey = workspaceKey('A')
    const draftId = sessionStorage.getItem(`${accountKey}:active-draft`)
    return JSON.parse(storage.getItem(`${accountKey}:draft:${draftId}`))
  }
  const remote = []
  const requests = []
  let online = false
  let revision = 0
  const receipts = new Map()
  globalThis.fetch = async (url, options) => {
    if (!options.method) return snapshot(revision, remote)
    const request = { base: baseOf(options), id: options.headers['Idempotency-Key'], body: options.body }
    requests.push(request)
    const saved = durableSnapshot().pending[0]
    assert.equal(saved.attempted, true)
    assert.deepEqual([saved.baseRevision, saved.mutationId, saved.body], [Number(request.base), request.id, request.body])
    if (receipts.has(request.id)) {
      assert.deepEqual(request, receipts.get(request.id).request)
      return ack(options)
    }
    assert.equal(Number(request.base), revision)
    revision++
    const updated = JSON.parse(request.body)
    const index = remote.findIndex((item) => item.id === updated.id)
    if (index < 0) remote.push(updated)
    else remote[index] = updated
    receipts.set(request.id, { request })
    if (!online) throw new TypeError('confirmation lost')
    return ack(options)
  }
  const workspace = useWorkspaceSync()
  const scope = workspace.select(account('A'), 'A')
  await workspace.load()
  const conv = useConversations(workspace)
  conv.appendMessage(scope, null, journal('x'.repeat(1024)))
  await tick()
  assert.equal(requests.length, 1)
  const firstRequest = { ...requests[0] }
  for (let index = 1; index < 100; index++) {
    conv.appendMessage(scope, conv.currentId.value, journal('x'.repeat(1024)))
  }
  assert.equal(workspace.localStatus.value, 'saved')
  const durable = durableSnapshot()
  assert.equal(durable.conversations[0].messages.length, 100)
  assert.equal(durable.pending.length, 2)
  assert.equal(durable.pending[0].body, firstRequest.body)
  assert.equal(JSON.parse(durable.pending[1].body).messages.length, 100)
  assert.ok(JSON.stringify(durable).length * 2 < 1024 * 1024)

  online = true
  const reopened = useWorkspaceSync()
  reopened.select(account('A'), 'A')
  await reopened.load()
  await reopened.retry()
  assert.deepEqual(requests[1], firstRequest)
  assert.equal(requests.length, 3)
  assert.equal(remote[0].messages.length, 100)
  assert.equal(reopened.data.value.workspaceRevision, 2)
  assert.deepEqual(reopened.data.value.pending, [])
})

test('restoring queues compacts known unsent snapshots while preserving uncertain requests and barriers', () => {
  const upsert = (mutationId, body, extra = {}) => ({
    kind: 'upsert', id: 'journal', mutationId, body: JSON.stringify({ id: 'journal', messages: [journal(body)] }),
    baseRevision: null, ...extra,
  })
  const oldRequest = upsert('uncertain', 'original', { baseRevision: 4 })
  const data = { pending: [
    oldRequest,
    upsert('unsent-1', 'older'),
    { kind: 'memory', mutationId: 'memory-1', baseRevision: null, body: '{"items":[]}' },
    upsert('unsent-2', 'latest'),
    { kind: 'memory', mutationId: 'memory-2', baseRevision: null, body: '{"items":[{"id":"latest-memory"}]}' },
    { kind: 'delete', id: 'journal', mutationId: 'delete', baseRevision: null, body: null },
    upsert('after-delete', 'replacement'),
    { kind: 'import', mutationId: 'import', baseRevision: null, body: '{"mode":"replace"}' },
    upsert('after-import', 'post-import'),
  ] }
  restoreQueue(data)
  assert.equal(data.pending.length, 7)
  assert.equal(data.pending[0].attempted, true)
  assert.equal(data.pending[0].body, oldRequest.body)
  assert.equal(JSON.parse(data.pending[1].body).messages[0].content, 'latest')
  assert.equal(data.pending[1].attempted, false)
  assert.equal(JSON.parse(data.pending[2].body).items[0].id, 'latest-memory')
  assert.deepEqual(data.pending.slice(3).map((operation) => operation.kind), ['delete', 'upsert', 'import', 'upsert'])
})

test('guest data, position, memory and profile survive A, logout, B and refresh', async () => {
  globalThis.localStorage = fakeStorage()
  const imports = []
  globalThis.fetch = async (url, options) => {
    const id = options.headers.Authorization.split(' ')[1]
    if (url.endsWith('/workspace')) {
      return snapshot(imports.filter((item) => item.id === id).length,
        [conversation(`${id}-1`), conversation(`${id}-2`)],
        memory([{ id: `${id}-memory`, status: 'active' }], id === 'A'))
    }
    if (url.endsWith('/auth/me')) return json(account(id))
    if (url.endsWith('/import-local')) {
      imports.push({ id, body: JSON.parse(options.body) })
      return ack(options, { ok: true })
    }
    assert.fail(url)
  }
  const workspace = useWorkspaceSync()
  const conv = useConversations(workspace)
  const profile = useProfile(workspace)
  const guest = workspace.select(null)
  conv.appendMessage(guest, null, journal('guest note'))
  const guestId = conv.currentId.value
  workspace.data.value.memory = memory([{ id: 'guest-memory' }], true)
  profile.draftName.value = 'Guest Name'
  await profile.saveProfile()

  workspace.select(account('A'), 'A')
  profile.hydrateFromUser(account('A'))
  assert.equal(conv.messages.value.length, 0)
  await workspace.load()
  conv.switchConversation('A-2')
  assert.equal(workspace.data.value.memory.items[0].id, 'A-memory')
  assert.equal(profile.displayName.value, 'name-A')
  await workspace.importGuest('merge')
  assert.equal(conv.currentId.value, 'A-2')

  workspace.select(null)
  assert.equal(conv.currentId.value, guestId)
  assert.equal(conv.messages.value[0].content, 'guest note')
  assert.equal(profile.displayName.value, 'Guest Name')
  assert.equal(workspace.data.value.memory.items[0].id, 'guest-memory')

  workspace.select(account('B'), 'B')
  await workspace.load()
  await workspace.importGuest('merge')
  conv.switchConversation('B-2')
  assert.equal(workspace.data.value.memory.memory_enabled, false)
  assert.deepEqual(imports.map(({ body }) => body.conversations[0].messages[0].content), ['guest note', 'guest note'])
  assert.deepEqual(imports.map(({ body }) => body.memory_items[0].id), [
    'guest:A:guest-memory', 'guest:B:guest-memory',
  ])
  assert.notEqual(imports[0].body.conversations[0].id, imports[1].body.conversations[0].id)
  localStorage.setItem('rt_token', 'B')
  const auth = useAuth()
  const restored = await auth.refreshMe()
  const fresh = useWorkspaceSync()
  fresh.select(restored, auth.token.value)
  const restoredConv = useConversations(fresh)
  assert.equal(restoredConv.currentId.value, 'B-2')
  await fresh.load()
  assert.equal(restoredConv.messages.value[0].content, 'B-2')
})

test('the standalone legacy diary migrates while shared legacy keys stay untouched', () => {
  const oldConversations = JSON.stringify([conversation('unknown-owner')])
  globalThis.localStorage = fakeStorage({
    rt_messages: JSON.stringify([journal('old guest')]),
    rt_conversations: oldConversations,
    rt_memory_items: '[{"id":"unknown-memory"}]',
    rt_memory_enabled: '1',
  })
  const workspace = useWorkspaceSync()
  workspace.select(null)
  assert.equal(workspace.guestSnapshot().conversations[0].messages[0].content, 'old guest')
  assert.deepEqual(workspace.guestSnapshot().memory, memory())
  workspace.commit()
  assert.equal(localStorage.getItem('rt_conversations'), oldConversations)
  assert.ok(localStorage.getItem('rt_messages'))
  const fresh = useWorkspaceSync()
  fresh.select(null)
  assert.equal(fresh.guestSnapshot().conversations.length, 1)
})

test('late reads, proposals and profile responses cannot affect the next identity', async () => {
  globalThis.localStorage = fakeStorage()
  const lateRead = deferred()
  const lateProposal = deferred()
  const lateProfile = deferred()
  globalThis.fetch = async (url, options) => {
    const id = options.headers.Authorization.split(' ')[1]
    if (url.endsWith('/workspace')) {
      if (id === 'A') return lateRead.promise // Ignore abort to check the identity guard.
      return snapshot(0, [conversation('B')])
    }
    if (url.endsWith('/propose')) return lateProposal.promise
    if (url.endsWith('/profile')) return lateProfile.promise
    assert.fail(url)
  }
  const workspace = useWorkspaceSync()
  const conv = useConversations(workspace)
  const profile = useProfile(workspace)
  const memories = useMemory(workspace, {
    getApiKey: () => 'fake',
    getModel: () => 'fake',
    getUserText: () => 'A journal',
  })
  workspace.select(account('A'), 'A')
  workspace.data.value.memoryLoaded = true
  memories.memoryEnabled.value = true
  const pullA = workspace.load()
  const proposeA = memories.proposeMemoriesFromSegment({ silent: true })
  const profileA = profile.saveProfile()
  await tick()
  memories.resetMemoryPanel()
  workspace.select(account('B'), 'B')
  profile.resetProfilePanel()
  profile.hydrateFromUser(account('B'))
  await workspace.load()
  lateRead.resolve(snapshot(0, [conversation('A')]))
  lateProposal.resolve(json({ proposed: [{ fact_text: 'A secret' }] }))
  lateProfile.resolve(json(account('A')))
  assert.equal(await pullA, false)
  assert.equal((await proposeA).reason, 'cancelled')
  assert.equal(await profileA, false)
  assert.equal(conv.messages.value[0].content, 'B')
  assert.deepEqual(workspace.data.value.memory.items, [])
  assert.equal(profile.displayName.value, 'name-B')
  assert.equal(memories.memoryProposing.value, false)
})

test('stopped replies stay in their own conversation and late callbacks cannot write across scopes', () => {
  globalThis.localStorage = fakeStorage()
  const workspace = useWorkspaceSync()
  const conv = useConversations(workspace)
  const guest = workspace.select(null)
  const replies = usePersonaReply({ scope: workspace.scope, ...conv, onFinish() {} })
  const persona = { id: 'gentle', name: '小暖' }
  conv.appendMessage(guest, null, journal('guest note'))
  const firstId = conv.currentId.value
  const firstReply = replies.startReply(persona)
  firstReply.message.content = 'partial'
  assert.equal(conv.messages.value.length, 1)
  assert.equal(replies.visibleMessages.value.at(-1).content, 'partial')
  replies.stopGeneration()
  assert.equal(firstReply.controller.signal.aborted, true)
  conv.newConversation()
  conv.appendMessage(guest, conv.currentId.value, journal('next note'))
  replies.finishReply(firstReply, 'complete')
  assert.deepEqual(conv.messages.value, [journal('next note')])
  conv.switchConversation(firstId)
  assert.equal(conv.messages.value.at(-1).responseState, 'cancelled')
  assert.equal(conv.messages.value.at(-1).content, 'partial')
  assert.deepEqual(conv.messages.value.filter(isContextMessage), [journal('guest note')])

  const deletedReply = replies.startReply(persona)
  replies.stopGeneration({ discard: true })
  conv.deleteConversation(firstId)
  replies.finishReply(deletedReply, 'complete')
  assert.deepEqual(conv.messages.value, [journal('next note')])
  const staleReply = replies.startReply(persona)
  workspace.select(account('B'), 'B')
  assert.deepEqual(replies.visibleMessages.value, [])
  replies.finishReply(staleReply, 'complete')
  replies.stopGeneration()
  assert.deepEqual(conv.messages.value, [])
  assert.equal(replies.loading.value, false)
})

test('a failed initial pull keeps edits without inventing a base revision', async () => {
  globalThis.localStorage = fakeStorage()
  let offline = true
  const sent = []
  globalThis.fetch = async (url, options) => {
    if (offline) throw new TypeError('offline')
    if (options.method === 'PUT') {
      sent.push(JSON.parse(options.body))
      return ack(options)
    }
    return snapshot(9, [conversation('cloud note')])
  }
  const old = useWorkspaceSync()
  const oldScope = old.select(account('A'), 'A')
  assert.equal(await old.load(), false)
  assert.equal(old.phase.value, 'loadFailed')
  assert.equal(old.canEditMemory.value, false)
  const conv = useConversations(old)
  conv.appendMessage(oldScope, null, journal('offline note'))
  assert.equal(old.localStatus.value, 'saved')
  assert.equal(old.data.value.pending.length, 1)
  assert.deepEqual(sent, [])

  offline = false
  const fresh = useWorkspaceSync()
  fresh.select(account('A'), 'A')
  await fresh.load()
  await fresh.retry()
  assert.equal(fresh.phase.value, 'ready')
  assert.equal(fresh.needsReview.value, true)
  assert.equal(fresh.data.value.pending[0].baseRevision, null)
  assert.deepEqual(sent, [])
  await fresh.fetchReview()
  assert.equal(fresh.resolveReview('local'), true)
  await fresh.retry()
  assert.equal(fresh.canEditMemory.value, true)
  assert.deepEqual(fresh.data.value.conversations.map((item) => item.title), ['cloud note', 'offline note'])
  assert.equal(sent[0].messages[0].content, 'offline note')
  assert.deepEqual(fresh.data.value.pending, [])
})

test('in-flight saves serialize and failed deletions are retried', async () => {
  globalThis.localStorage = fakeStorage()
  const firstSave = deferred()
  const requests = []
  let rejectDelete = true
  globalThis.fetch = async (url, options) => {
    if (!options.method) return snapshot(3)
    requests.push({ method: options.method, token: options.headers.Authorization, body: options.body, options })
    if (requests.length === 1) return firstSave.promise
    if (options.method === 'DELETE' && rejectDelete) throw new TypeError('offline')
    return ack(options)
  }
  const workspace = useWorkspaceSync()
  const session = workspace.select(account('A'), 'A')
  await workspace.load()
  const conv = useConversations(workspace)
  conv.appendMessage(session, null, journal('first'))
  await tick()
  conv.appendMessage(session, conv.currentId.value, journal('second'))
  await tick()
  assert.equal(requests.length, 1)
  firstSave.resolve(ack(requests[0].options))
  await workspace.retry()
  assert.deepEqual(requests.map((req) => JSON.parse(req.body).messages.length), [1, 2])

  conv.deleteConversation(conv.currentId.value)
  await tick()
  assert.equal(workspace.issue.value.kind, 'retry')
  assert.equal(conv.currentId.value, null)
  assert.equal(JSON.parse(localStorage.getItem(workspaceKey('A'))).pending[0].kind, 'delete')
  rejectDelete = false
  await workspace.retry()
  assert.equal(workspace.issue.value, null)
  assert.deepEqual(requests.map((req) => req.method), ['PUT', 'PUT', 'DELETE', 'DELETE'])
  assert.ok(requests.every((req) => req.token === 'Bearer A'))
  assert.equal(requests[2].options.headers['Idempotency-Key'], requests[3].options.headers['Idempotency-Key'])
  assert.deepEqual(requests.map((req) => baseOf(req.options)), ['3', '4', '5', '5'])
})

test('replays the exact durable request after a lost confirmation, then stops on a newer cloud revision', async () => {
  globalThis.localStorage = fakeStorage()
  let revision = 7
  const replies = new Map()
  const calls = []
  const remote = [conversation('other')]
  let loseResponse = true
  globalThis.fetch = async (url, options) => {
    if (!options.method) return snapshot(revision, remote)
    const base = baseOf(options)
    const mutationId = options.headers['Idempotency-Key']
    const persisted = JSON.parse(localStorage.getItem(workspaceKey('A'))).pending[0]
    assert.deepEqual([persisted.baseRevision, persisted.mutationId, persisted.body],
      [Number(base), mutationId, options.body])
    const request = { base, mutationId, body: options.body }
    calls.push(request)
    if (replies.has(mutationId)) {
      assert.deepEqual(request, replies.get(mutationId))
      return ack(options)
    }
    if (Number(base) !== revision) {
      return json({ detail: { code: 'REVISION_CONFLICT', current_revision: revision, message: '需核对' } }, 412)
    }
    replies.set(mutationId, request)
    revision++
    if (loseResponse) {
      loseResponse = false
      throw new TypeError('response was lost')
    }
    return ack(options)
  }
  const ws = useWorkspaceSync()
  const scope = ws.select(account('A'), 'A')
  await ws.load()
  const conv = useConversations(ws)
  conv.appendMessage(scope, null, journal('first'))
  await tick()
  assert.equal(ws.issue.value.kind, 'retry')
  conv.appendMessage(scope, conv.currentId.value, journal('second'))
  revision++ // Another client writes after the acknowledged version was lost.

  await ws.retry()
  assert.deepEqual(calls[0], calls[1])
  assert.equal(calls[2].base, '8')
  assert.equal(ws.issue.value.kind, 'conflict')
  assert.equal(ws.data.value.workspaceRevision, 8)
  assert.equal(ws.data.value.pending[0].baseRevision, 8)
  assert.equal((JSON.parse(ws.data.value.pending[0].body)).messages.at(-1).content, 'second')
  await ws.fetchReview()
  assert.equal(ws.reviewCloud.value.workspace_revision, 9)
  assert.equal(ws.data.value.pending[0].baseRevision, 8)
  assert.equal(ws.resolveReview('local'), true)
  await ws.retry()
  assert.equal(calls[3].base, '9')
  assert.notEqual(calls[3].mutationId, calls[2].mutationId)
  assert.equal(ws.data.value.workspaceRevision, 10)
  assert.ok(ws.data.value.conversations.some((item) => item.id === 'other'))
})

test('a post-retry snapshot that removes the active conversation cancels its stream', async () => {
  for (const remaining of [[], [conversation('remaining')]]) {
    globalThis.localStorage = fakeStorage()
    const deleted = conversation('deleted-in-another-tab')
    let remoteDeleted = false
    const writes = []
    globalThis.fetch = async (url, options) => {
      if (!options.method) {
        assert.equal(url, '/api/me/workspace')
        return remoteDeleted ? snapshot(2, remaining) : snapshot(0, [deleted, ...remaining])
      }
      assert.equal(options.method, 'PUT')
      writes.push(options)
      if (writes.length === 1) throw new TypeError('write committed, response lost')
      return ack(options)
    }

    const workspace = useWorkspaceSync()
    const session = workspace.select(account('A'), 'A')
    await workspace.load()
    const conv = useConversations(workspace)
    conv.appendMessage(session, deleted.id, journal('saved before the response was lost'))
    await tick()
    assert.equal(workspace.issue.value.kind, 'retry')

    let resets = 0
    const replies = usePersonaReply({
      scope: workspace.scope, ...conv,
      onFinish: () => assert.fail('the removed conversation must not be saved again'),
      onTargetLost: () => { resets++ },
    })
    const persona = { id: 'gentle', name: '小暖' }
    const reply = replies.startReply(persona)
    const firstDelta = deferred()
    let cancelled = false
    const body = new ReadableStream({
      start(controller) {
        controller.enqueue(new TextEncoder().encode('event: delta\ndata: {"text":"部分回复"}\n\n'))
      },
      cancel() { cancelled = true },
    })
    const streamEnded = assert.rejects(readChatReply(
      new Response(body, { headers: { 'Content-Type': 'text/event-stream' } }),
      {
        signal: reply.controller.signal,
        onText(text) {
          if (replies.isCurrentReply(reply)) reply.message.content += text
          firstDelta.resolve()
        },
      },
    ), { name: 'AbortError' })

    try {
      await firstDelta.promise
      assert.equal(replies.visibleMessages.value.at(-1).content, '部分回复')
      remoteDeleted = true
      await workspace.retry()
      assert.equal(workspace.data.value.workspaceRevision, 2)
      assert.equal(conv.currentId.value, remaining[0]?.id ?? null)
      assert.equal(reply.controller.signal.aborted, true)
      await streamEnded
      assert.equal(cancelled, true)
      assert.equal(body.locked, false)
      assert.equal(replies.activeReply.value, null)
      assert.equal(replies.loading.value, false)
      assert.equal(resets, 1)
      assert.deepEqual(replies.visibleMessages.value, remaining[0]?.messages ?? [])

      const next = replies.startReply(persona)
      assert.equal(next?.conversationId, remaining[0]?.id)
      replies.finishReply(reply, 'complete')
      assert.equal(replies.activeReply.value, next)
      replies.stopGeneration({ discard: true })
      assert.equal(writes.length, 2)
      assert.equal(writes[1].headers['Idempotency-Key'], writes[0].headers['Idempotency-Key'])
    } finally {
      reply.controller.abort()
      await streamEnded
    }
  }
})

test('428 and reused mutation IDs suspend automatic retry and keep the saved request', async () => {
  for (const [status, code, kind] of [
    [428, 'MUTATION_HEADERS_REQUIRED', 'reload'],
    [409, 'MUTATION_ID_REUSED', 'review'],
  ]) {
    globalThis.localStorage = fakeStorage()
    let writes = 0
    globalThis.fetch = async (url, options) => {
      if (!options.method) return snapshot(3)
      writes++
      return json({ detail: { code, message: '结构化服务端提示' } }, status)
    }
    const ws = useWorkspaceSync()
    const scope = ws.select(account('A'), 'A')
    await ws.load()
    useConversations(ws).appendMessage(scope, null, journal('keep me'))
    await tick()
    assert.equal(ws.issue.value.kind, kind)
    assert.match(ws.issue.value.message, status === 428 ? /刷新页面/ : /MUTATION_ID_REUSED/)
    await ws.retry()
    assert.equal(writes, 1)
    const saved = JSON.parse(localStorage.getItem(workspaceKey('A'))).pending[0]
    assert.equal(JSON.parse(saved.body).messages[0].content, 'keep me')
    assert.equal(saved.baseRevision, 3)
  }
})

test('pending requests survive two page caches and are discoverable after the original page closes', () => {
  const originalSessionStorage = Object.getOwnPropertyDescriptor(globalThis, 'sessionStorage')
  globalThis.localStorage = fakeStorage()
  const key = workspaceKey('A')
  Object.defineProperty(globalThis, 'sessionStorage', { configurable: true, writable: true, value: fakeStorage() })
  try {
    const first = openWorkspaceStorage(key, true)
    first.data.pending.push({ mutationId: 'pending-first' })
    assert.equal(first.save(first.data), true)
    globalThis.sessionStorage = fakeStorage()
    const second = openWorkspaceStorage(key, true)
    assert.equal(second.data.pending.length, 0)
    second.data.pending.push({ mutationId: 'pending-second' })
    assert.equal(second.save(second.data), true)

    globalThis.sessionStorage = fakeStorage()
    const reopened = openWorkspaceStorage(key, true)
    const discovered = reopened.listDrafts()
    assert.equal(discovered.length, 2)
    const savedIds = discovered.map(({ id }) => reopened.recoverDraft(id).pending[0].mutationId)
    assert.deepEqual(savedIds.sort(), ['pending-first', 'pending-second'])
  } finally {
    if (originalSessionStorage) {
      Object.defineProperty(globalThis, 'sessionStorage', originalSessionStorage)
    } else {
      delete globalThis.sessionStorage
    }
  }
})

test('late import confirmation does not reload or modify the next account', async () => {
  globalThis.localStorage = fakeStorage()
  const lateImport = deferred()
  let originalRequest
  const reads = []
  globalThis.fetch = async (url, options) => {
    const owner = options.headers.Authorization.split(' ')[1]
    if (!options.method) {
      reads.push(owner)
      return snapshot(0, [conversation(owner)])
    }
    originalRequest = options
    return lateImport.promise
  }
  const ws = useWorkspaceSync()
  const conv = useConversations(ws)
  const guest = ws.select(null)
  conv.appendMessage(guest, null, journal('guest source'))
  ws.select(account('A'), 'A')
  await ws.load()
  const importing = ws.importGuest('replace')
  await tick()
  assert.equal(ws.importPending.value, true)
  assert.equal(originalRequest.headers.Authorization, 'Bearer A')
  ws.select(account('B'), 'B')
  await ws.load()
  lateImport.resolve(ack(originalRequest))
  assert.equal(await importing, false)
  assert.equal(ws.importResult.value, null)
  assert.equal(conv.messages.value[0].content, 'B')
  assert.deepEqual(reads, ['A', 'B'])
  assert.equal(JSON.parse(localStorage.getItem(workspaceKey('A'))).pending[0].kind, 'import')
})

test('returning to the same account waits for its old write and uses the new token', async () => {
  globalThis.localStorage = fakeStorage()
  const lateWrite = deferred()
  const requests = []
  globalThis.fetch = async (url, options) => {
    const token = options.headers.Authorization
    requests.push({ token, method: options.method || 'GET', options })
    if (!options.method) {
      const changed = token === 'Bearer A-new' && requests.some((req) => req.token === token && req.method === 'PUT')
      const oldBody = requests.find((req) => req.method === 'PUT')?.options.body
      return changed ? snapshot(1, [JSON.parse(oldBody)]) : snapshot(0)
    }
    if (token === 'Bearer A-old') return lateWrite.promise
    return ack(options)
  }
  const workspace = useWorkspaceSync()
  const conv = useConversations(workspace)
  const old = workspace.select(account('A'), 'A-old')
  await workspace.load()
  conv.appendMessage(old, null, journal('saved while signing out'))
  await tick()
  workspace.select(account('B'), 'B')
  await workspace.load()
  assert.deepEqual(conv.messages.value, [])
  workspace.select(account('A'), 'A-new')
  const sameAccountLoad = workspace.load()
  await tick()
  assert.equal(requests.some((req) => req.token === 'Bearer A-new'), false)
  lateWrite.resolve(ack(requests.find((req) => req.method === 'PUT').options))
  await sameAccountLoad
  await workspace.retry()
  assert.deepEqual(conv.messages.value, [journal('saved while signing out')])
  assert.deepEqual(requests.filter((req) => req.method === 'PUT').map((req) => req.token), [
    'Bearer A-old', 'Bearer A-new',
  ])
})

test('local storage write failure has a recoverable state', async () => {
  const storage = fakeStorage()
  globalThis.localStorage = { ...storage, setItem() { throw new Error('quota') } }
  const workspace = useWorkspaceSync()
  const guest = workspace.select(null)
  const conv = useConversations(workspace)
  conv.appendMessage(guest, null, journal('still in memory'))
  assert.equal(workspace.localStatus.value, 'failed')
  assert.equal(conv.messages.value[0].content, 'still in memory')
  globalThis.localStorage = storage
  await workspace.retry()
  assert.equal(workspace.localStatus.value, 'saved')
  assert.ok(storage.getItem(workspaceKey()))
})

test('network failure during auth restore preserves the token and a late result cannot relogin', async () => {
  globalThis.localStorage = fakeStorage({ rt_token: 'A' })
  globalThis.fetch = async () => { throw new TypeError('offline') }
  const auth = useAuth()
  assert.equal(await auth.refreshMe(), null)
  assert.equal(auth.restoreState.value, 'failed')
  assert.equal(localStorage.getItem('rt_token'), 'A')
  const late = deferred()
  globalThis.fetch = () => late.promise
  const result = auth.refreshMe()
  auth.logout()
  late.resolve(json(account('A')))
  assert.equal(await result, null)
  assert.equal(auth.isLoggedIn.value, false)
  assert.equal(localStorage.getItem('rt_token'), null)
})
