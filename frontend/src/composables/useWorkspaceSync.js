
import { computed, reactive, ref, shallowRef } from 'vue'
import { getWorkspace, sendMutation } from '../repos/apiWorkspaceRepo.js'
import { emptyWorkspace, openWorkspaceStorage, readWorkspace, workspaceKey } from '../repos/localWorkspaceRepo.js'
import { enqueueMutation, hasValidBody, queueNeedsReview, rebaseQueue, restoreQueue } from '../repos/workspaceQueue.js'

const noBaseIssue = { kind: 'review', message: '待同步改动缺少可核对的云端版本，请先核对。' }

function classifyWriteError(error) {
  if (error.status === 412) return { kind: 'conflict', message: error.message, remoteRevision: error.currentRevision }
  if (error.status === 428) return { kind: 'reload', message: '同步接口已更新，请刷新页面。待同步改动已保留。' }
  if (error.status === 409 && error.code === 'MUTATION_ID_REUSED') {
    return { kind: 'review', message: '变更标识已用于另一份请求，请核对后处理（MUTATION_ID_REUSED）。' }
  }
  if (error.status === 401 || error.status === 403) {
    return { kind: 'reauth', message: '登录状态已失效，请重新登录。待同步改动已保留。' }
  }
  if (error.retryable === true || !error.status || error.status >= 500 || error.status === 429) {
    return { kind: 'retry', message: error.status ? error.message : '云端确认未收到，请检查网络后重试。' }
  }
  return { kind: 'review', message: error.message }
}

function applySnapshot(target, remote) {
  target.workspaceRevision = remote.workspace_revision
  target.conversations = remote.conversations
  target.memory = remote.memory
  target.memoryLoaded = true
  target.refreshAfterQueue = false
  target.refreshAfterImport = false
  selectCurrent(target)
}

function selectCurrent(target) {
  if (!target.conversations.some((item) => item.id === target.currentId)) {
    const latest = target.conversations.reduce((best, item) =>
      !best || item.updatedAt > best.updatedAt ? item : best, null)
    target.currentId = latest?.id ?? null
  }
}

function showRebasedData(target, remote) {
  const previous = target.currentId
  applySnapshot(target, remote)
  for (const operation of target.pending) {
    const { id, kind, body } = operation
    if (kind === 'memory') target.memory = JSON.parse(body)
    if (kind === 'upsert' || kind === 'delete') {
      target.conversations = target.conversations.filter((conv) => conv.id !== id)
      if (kind === 'upsert') target.conversations.push(JSON.parse(body))
    }
  }
  target.currentId = previous
  selectCurrent(target)
}

export function useWorkspaceSync() {
  const scope = shallowRef(null)
  const data = ref(emptyWorkspace())
  const phase = ref('idle')
  const transientIssue = ref(null)
  const syncing = ref(false)
  const localStatus = ref('')
  const reviewCloud = shallowRef(null)
  const importResult = shallowRef(null)
  const caches = new Map()
  const writes = new Map()
  let loadController
  let reviewController

  const issue = computed(() => data.value.issue || transientIssue.value)
  const needsReview = computed(() => ['conflict', 'review'].includes(issue.value?.kind))
  const hasPending = computed(() => !!data.value.pending.length)
  const importPending = computed(() =>
    data.value.refreshAfterImport || data.value.pending.some((operation) => operation.kind === 'import')
  )
  const canEditMemory = computed(() =>
    !!scope.value && (!scope.value.token || data.value.memoryLoaded) && !importPending.value
  )
  const canResubmit = computed(() => data.value.pending.every(hasValidBody))

  function select(user, token = '') {
    loadController?.abort()
    reviewController?.abort()
    const key = workspaceKey(user?.id)
    if (!caches.has(key)) {
      const storage = openWorkspaceStorage(key, !!token)
      restoreQueue(storage.data)
      caches.set(key, { ...storage, data: reactive(storage.data), localStatus: '' })
    }
    const cache = caches.get(key)
    scope.value = { key, userId: user?.id, token, cache }
    data.value = cache.data
    localStatus.value = cache.localStatus
    phase.value = token ? 'loading' : 'guest'
    transientIssue.value = null
    reviewCloud.value = null
    importResult.value = null
    syncing.value = false
    if (queueNeedsReview(data.value.pending) && !data.value.issue) setReviewIssue(noBaseIssue)
    return scope.value
  }

  function persist(session = scope.value, snapshot = session?.cache.data) {
    if (!session) return false
    const ok = session.cache.save(snapshot)
    session.cache.localStatus = ok ? 'saved' : 'failed'
    if (scope.value === session) localStatus.value = session.cache.localStatus
    return ok
  }

  function setReviewIssue(error) {
    data.value.issue = error
    reviewCloud.value = null
    persist()
  }

  function commit(operation) {
    const session = scope.value
    if (!session) return
    if (session.token && operation) {
      enqueueMutation(operation, data.value)
      if (queueNeedsReview(data.value.pending) && !data.value.issue) {
        setReviewIssue(noBaseIssue)
        return
      }
    }
    persist(session)
    if (operation) void flush()
  }

  async function pull(session, signal) {
    const remote = await getWorkspace({ token: session.token, signal })
    if (scope.value !== session || signal?.aborted) return false
    if (hasPending.value) {
      // 即使服务器版本已经变化，也先用原请求重试。服务器可能确认早前的提交。
      data.value.refreshAfterQueue = true
    } else {
      applySnapshot(data.value, remote)
    }
    persist(session)
    return true
  }

  async function load() {
    const session = scope.value
    if (!session?.token) return false
    loadController?.abort()
    const controller = new AbortController()
    loadController = controller
    phase.value = 'loading'
    try {
      await writes.get(session.key)
      if (scope.value !== session || controller.signal.aborted) return false
      if (!await pull(session, controller.signal)) return false
      phase.value = 'ready'
      void flush()
      return true
    } catch {
      if (scope.value === session && !controller.signal.aborted) phase.value = 'loadFailed'
      return false
    } finally {
      if (loadController === controller) loadController = undefined
    }
  }

  function acknowledge(operation, result) {
    const snapshot = data.value
    snapshot.pending.shift()
    snapshot.workspaceRevision = result.workspace_revision
    const next = snapshot.pending[0]
    if (next && next.baseRevision == null) next.baseRevision = result.workspace_revision
    if (operation.kind === 'import') {
      snapshot.refreshAfterImport = true
      importResult.value = result
    }
  }

  async function flush() {
    const session = scope.value
    if (!session?.token || phase.value !== 'ready' || issue.value) return
    if (writes.has(session.key)) return writes.get(session.key)
    if (!hasPending.value && !data.value.refreshAfterQueue && !data.value.refreshAfterImport) return
    syncing.value = true
    const canSend = () => scope.value === session && phase.value === 'ready' && !issue.value
    const job = Promise.resolve().then(async () => {
      while (canSend() && hasPending.value) {
        const operation = data.value.pending[0]
        if (queueNeedsReview(data.value.pending)) {
          setReviewIssue(noBaseIssue)
          break
        }
        // 无法持久化时停止发送，确保页面崩溃后仍可重放已经发送的请求。
        operation.attempted = true
        if (!persist(session)) break
        let result
        try {
          result = await sendMutation(operation, session.token)
        } catch (error) {
          if (scope.value === session) {
            const failure = classifyWriteError(error)
            if (['conflict', 'review'].includes(failure.kind)) setReviewIssue(failure)
            else {
              transientIssue.value = failure
              data.value.refreshAfterQueue = true
              persist(session)
            }
          }
          break
        }
        if (scope.value !== session) break
        acknowledge(operation, result)
        if (!persist(session)) break
      }
      if (canSend() && !hasPending.value && localStatus.value !== 'failed' &&
          (data.value.refreshAfterQueue || data.value.refreshAfterImport)) {
        try {
          await pull(session)
        } catch {
          if (canSend()) phase.value = 'loadFailed'
        }
      }
    }).finally(() => {
      writes.delete(session.key)
      if (scope.value === session) {
        syncing.value = false
        // 拉取期间新增的写入等待前一请求退出。
        if (canSend() && hasPending.value && localStatus.value !== 'failed') void flush()
      }
    })
    writes.set(session.key, job)
    return job
  }

  async function retry() {
    if (localStatus.value === 'failed' && !persist()) return
    if (phase.value === 'loadFailed') return load()
    if (transientIssue.value?.kind === 'retry') transientIssue.value = null
    await flush()
  }

  async function fetchReview() {
    const session = scope.value
    if (!session?.token || !needsReview.value) return
    reviewController?.abort()
    const controller = new AbortController()
    reviewController = controller
    reviewCloud.value = null
    try {
      const remote = await getWorkspace({ token: session.token, signal: controller.signal })
      if (scope.value === session && !controller.signal.aborted && needsReview.value) {
        reviewCloud.value = remote
      }
    } catch (error) {
      if (scope.value === session && !controller.signal.aborted) throw error
    } finally {
      if (reviewController === controller) reviewController = undefined
    }
  }

  function resolveReview(choice) {
    const session = scope.value
    const remote = reviewCloud.value
    if (!session?.token || !needsReview.value || !remote || syncing.value ||
        (choice === 'local' && !canResubmit.value)) return false
    const snapshot = {
      ...data.value,
      issue: null,
      pending: choice === 'local' ? rebaseQueue(data.value.pending, remote) : [],
    }
    showRebasedData(snapshot, remote)
    if (!persist(session, snapshot)) return false
    loadController?.abort()
    Object.assign(data.value, snapshot)
    reviewCloud.value = null
    transientIssue.value = null
    phase.value = 'ready'
    void flush()
    return true
  }

  function guestSnapshot() {
    const key = workspaceKey()
    return caches.get(key)?.data || readWorkspace(key)
  }

  function listDrafts() {
    return scope.value?.cache.listDrafts() || []
  }

  async function recoverDraft(id) {
    const session = scope.value
    if (!session?.token || syncing.value || hasPending.value || importPending.value) return false
    const saved = session.cache.recoverDraft(id)
    if (!saved) return false
    restoreQueue(saved)
    Object.assign(data.value, saved)
    transientIssue.value = null
    reviewCloud.value = null
    importResult.value = null
    if (!data.value.issue && queueNeedsReview(saved.pending)) setReviewIssue(noBaseIssue)
    await load()
    return scope.value === session
  }

  async function importGuest(mode) {
    const session = scope.value
    if (!session?.token || phase.value !== 'ready' || issue.value || importPending.value) return false
    await flush()
    if (scope.value !== session || phase.value !== 'ready' || issue.value ||
        hasPending.value || importPending.value) return false
    const guest = guestSnapshot()
    const importedId = (id) => `guest:${encodeURIComponent(session.userId)}:${encodeURIComponent(id)}`
    const guestMemoryIds = new Set(guest.memory.items.map((item) => item.id))
    importResult.value = null
    commit({ kind: 'import', payload: {
      conversations: guest.conversations.map((conv) => ({ ...conv, id: importedId(conv.id) })),
      memory_items: guest.memory.items.map((item) => ({
        ...item, id: importedId(item.id),
        related_id: guestMemoryIds.has(item.related_id) ? importedId(item.related_id) : item.related_id,
      })),
      memory_enabled: guest.memory.memory_enabled,
      mode,
    } })
    await writes.get(session.key)
    return scope.value === session
  }

  return { scope, data, phase, issue, syncing, localStatus, canEditMemory, hasPending, importPending,
    needsReview, canResubmit, reviewCloud, importResult, select, load, retry, commit, guestSnapshot,
    importGuest, fetchReview, resolveReview, listDrafts, recoverDraft }
}

