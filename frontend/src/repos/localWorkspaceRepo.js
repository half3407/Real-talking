import { LS, genId, lsGetJson, lsGetRaw, lsRemove, lsSetRaw } from '../api/localStore.js'

const guestKey = 'rt_workspace_v2:guest'

export function workspaceKey(userId) {
  return userId == null ? guestKey : `rt_workspace_v2:account:${encodeURIComponent(userId)}`
}

export function emptyWorkspace() {
  return {
    conversations: [],
    currentId: null,
    memory: { memory_enabled: false, items: [] },
    memoryLoaded: false,
    profile: { display_name: '我', avatar_id: 1 },
    workspaceRevision: null,
    pending: [],
    issue: null,
    refreshAfterQueue: false,
    refreshAfterImport: false,
  }
}

export function readWorkspace(key) {
  const saved = lsGetJson(key, null)
  if (saved) return { ...emptyWorkspace(), ...saved }
  const data = emptyWorkspace()
  // rt_messages 早于账号功能。之后共用的 rt_conversations、rt_memory_* 等键
  // 无法区分游客和账号，原样保留，既不展示也不自动导入。
  if (key === guestKey) {
    const messages = lsGetJson(LS.MESSAGES_LEGACY, [])
    if (Array.isArray(messages) && messages.length > 0 &&
        messages.every((message) => message && typeof message.content === 'string')) {
      const id = 'legacy-rt-messages'
      const title = messages.find((message) => message.role === 'user')?.content
      const now = Date.now()
      data.conversations.push({
        id, title: String(title || '').trim().slice(0, 18), messages, createdAt: now, updatedAt: now,
      })
      data.currentId = id
    }
  }
  return data
}

// 干净快照按账号保存。待同步草稿按页面保存，避免两个页面互相覆盖待发送请求。
export function openWorkspaceStorage(key, account) {
  const tabSlot = `${key}:active-draft`
  const draftPrefix = `${key}:draft:`
  const draftsEnabled = account && (typeof window !== 'undefined' || typeof sessionStorage !== 'undefined')
  let draftKey
  let lastDraft

  function selectDraft(clientId) {
    draftKey = draftPrefix + clientId
    lastDraft = lsGetRaw(draftKey)
    try {
      sessionStorage.setItem(tabSlot, clientId)
    } catch {
      // 仍可写入本机草稿，之后从账号菜单恢复。
    }
  }

  if (draftsEnabled) {
    try {
      selectDraft(sessionStorage.getItem(tabSlot) || genId())
    } catch {
      selectDraft(genId())
    }
  }

  const data = readWorkspace(lastDraft ? draftKey : key)
  // 旧版队列原先写在共享账号键上。只有从它恢复的页面可以确认清除此副本。
  let legacyQueue = data.legacyQueue ||
    (!lastDraft && data.pending.length ? JSON.stringify(data.pending) : null)
  if (legacyQueue) data.legacyQueue = legacyQueue

  function save(snapshot) {
    const durableDraft = snapshot.pending.length || snapshot.refreshAfterImport
    const { legacyQueue: _migration, savedAt: _date, ...clean } = snapshot
    const serialized = JSON.stringify(durableDraft ? { ...snapshot, savedAt: Date.now() } : clean)
    if (!draftsEnabled) return lsSetRaw(key, serialized)
    // 从已有标签页复制出来的页面可能继承 sessionStorage。
    if (lsGetRaw(draftKey) !== lastDraft) selectDraft(genId())
    if (durableDraft) {
      if (!lsSetRaw(draftKey, serialized)) return false
      lastDraft = serialized
      return true
    }
    const shared = lsGetJson(key, null)
    const canUpdate = !shared?.pending?.length || JSON.stringify(shared.pending) === legacyQueue
    if (canUpdate) {
      if (!lsSetRaw(key, serialized)) return false
      if (lastDraft && lsRemove(draftKey)) lastDraft = null
      return true
    }
    if (!lsSetRaw(draftKey, serialized)) return false
    lastDraft = serialized
    return true
  }

  function listDrafts() {
    if (!draftsEnabled) return []
    const drafts = []
    try {
      for (let index = 0; index < localStorage.length; index++) {
        const storageKey = localStorage.key(index)
        if (!storageKey?.startsWith(draftPrefix) || storageKey === draftKey) continue
        const snapshot = lsGetJson(storageKey, null)
        if (snapshot?.pending?.length || snapshot?.refreshAfterImport) {
          drafts.push({
            id: storageKey.slice(draftPrefix.length),
            count: snapshot.pending?.length || 0, savedAt: snapshot.savedAt,
          })
        }
      }
    } catch {
      return []
    }
    return drafts.sort((a, b) => b.savedAt - a.savedAt)
  }

  function recoverDraft(id) {
    if (!draftsEnabled || !id || id.includes(':')) return null
    const storageKey = draftPrefix + id
    const snapshot = readWorkspace(storageKey)
    if (!snapshot.pending.length && !snapshot.refreshAfterImport) return null
    selectDraft(id)
    if (!lastDraft) return null
    legacyQueue = snapshot.legacyQueue || legacyQueue
    return snapshot
  }

  return { data, save, listDrafts, recoverDraft }
}

export function hasLegacySharedData() {
  return ['rt_conversations', 'rt_memory_items', 'rt_display_name', 'rt_avatar_id']
    .some((key) => {
      const value = lsGetRaw(key)
      return value && value !== '[]'
    }) || lsGetRaw('rt_memory_enabled') === '1'
}
