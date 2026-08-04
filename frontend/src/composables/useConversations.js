/**
 * 多会话状态。
 * - 游客：localConversationsRepo
 * - 登录：读写云端 + 本机缓存
 */

import { ref, computed } from 'vue'
import { genId } from '../api/localStore.js'
import * as localRepo from '../repos/localConversationsRepo.js'
import * as apiRepo from '../repos/apiConversationsRepo.js'

export function deriveTitle(msgs) {
  const firstUser = msgs.find((m) => m.role === 'user')
  if (!firstUser) return '新对话'
  return firstUser.content.replace(/\s+/g, ' ').trim().slice(0, 18) || '新对话'
}

export function useConversations() {
  const conversations = ref([])
  const currentId = ref(null)
  const messages = ref([])
  /** 登录后为 true：save/delete 同步云端 */
  const cloudSync = ref(false)

  const sortedConversations = computed(() =>
    [...conversations.value].sort((a, b) => b.updatedAt - a.updatedAt)
  )

  function setCloudSync(on) {
    cloudSync.value = !!on
  }

  function persistLocalCache() {
    localRepo.saveConversations(conversations.value)
  }

  function saveCurrentId() {
    localRepo.setCurrentId(currentId.value)
  }

  async function pushCurrentToCloud() {
    if (!cloudSync.value || !currentId.value) return
    const conv = conversations.value.find((c) => c.id === currentId.value)
    if (!conv) return
    try {
      await apiRepo.upsert({
        id: conv.id,
        title: conv.title || '',
        messages: conv.messages || [],
        updatedAt: conv.updatedAt || Date.now(),
        createdAt: conv.createdAt || conv.updatedAt || Date.now(),
      })
    } catch (e) {
      console.warn('[conversations] 云同步失败', e)
    }
  }

  function saveConversation() {
    if (!currentId.value) {
      currentId.value = genId()
      conversations.value.unshift({
        id: currentId.value,
        title: '',
        updatedAt: Date.now(),
        createdAt: Date.now(),
        messages: messages.value,
      })
      saveCurrentId()
    }
    const conv = conversations.value.find((c) => c.id === currentId.value)
    if (conv) {
      conv.messages = messages.value
      conv.updatedAt = Date.now()
      if (!conv.createdAt) conv.createdAt = conv.updatedAt
      if (!conv.title) conv.title = deriveTitle(messages.value)
    }
    // 游客：只写本机；登录：本机缓存 + 云
    persistLocalCache()
    if (cloudSync.value) {
      // 不 await，避免卡住 UI；错误打日志
      pushCurrentToCloud()
    }
  }

  function newConversation(hooks = {}) {
    const cur = conversations.value.find((c) => c.id === currentId.value)
    if (cur && cur.messages.length === 0) return
    const id = genId()
    conversations.value.unshift({
      id,
      title: '',
      updatedAt: Date.now(),
      createdAt: Date.now(),
      messages: [],
    })
    currentId.value = id
    messages.value = conversations.value[0].messages
    saveCurrentId()
    persistLocalCache()
    if (cloudSync.value) pushCurrentToCloud()
    hooks.resetSpeakCounts?.()
    hooks.clearRoundRagCache?.()
    hooks.onSwitch?.()
  }

  function switchConversation(id, hooks = {}) {
    if (id === currentId.value) return false
    currentId.value = id
    const conv = conversations.value.find((c) => c.id === id)
    messages.value = conv ? conv.messages : []
    saveCurrentId()
    // 按该会话消息重算「本段用户话之后」的点卡次数（勿一律 reset）
    hooks.syncSpeakCounts?.()
    hooks.clearRoundRagCache?.()
    hooks.onSwitch?.()
    return true
  }

  async function deleteConversation(id, hooks = {}) {
    const i = conversations.value.findIndex((c) => c.id === id)
    if (i === -1) return
    conversations.value.splice(i, 1)
    if (cloudSync.value) {
      try {
        await apiRepo.remove(id)
      } catch (e) {
        console.warn('[conversations] 云删除失败', e)
      }
    }
    if (id === currentId.value) {
      if (conversations.value.length) {
        const next = sortedConversations.value[0]
        currentId.value = next.id
        messages.value = next.messages
      } else {
        currentId.value = null
        messages.value = []
      }
      saveCurrentId()
      hooks.onSwitch?.()
    }
    persistLocalCache()
  }

  function hydrateFromLocal() {
    conversations.value = localRepo.listConversations()
    currentId.value = localRepo.getCurrentId()

    const legacy = localRepo.takeLegacyMessages()
    if (legacy && legacy.length && conversations.value.length === 0) {
      const id = genId()
      conversations.value = [
        {
          id,
          title: deriveTitle(legacy),
          updatedAt: Date.now(),
          createdAt: Date.now(),
          messages: legacy,
        },
      ]
      currentId.value = id
      persistLocalCache()
      saveCurrentId()
    }

    let cur = conversations.value.find((c) => c.id === currentId.value)
    if (!cur && conversations.value.length) {
      cur = sortedConversations.value[0]
      currentId.value = cur.id
      saveCurrentId()
    }
    if (cur) messages.value = cur.messages
    else messages.value = []
  }

  /** 登录后用云端列表替换内存 */
  function hydrateFromCloudList(list) {
    const arr = Array.isArray(list) ? list : []
    conversations.value = arr.map((c) => ({
      id: c.id,
      title: c.title || '',
      updatedAt: c.updatedAt || c.updated_at || Date.now(),
      createdAt: c.createdAt || c.created_at || Date.now(),
      messages: Array.isArray(c.messages) ? c.messages : [],
    }))
    // 深拷贝 messages 数组，避免引用问题
    conversations.value.forEach((c) => {
      c.messages = c.messages.map((m) => ({ ...m }))
    })
    persistLocalCache()
    if (conversations.value.length) {
      const prefer = conversations.value.find((c) => c.id === currentId.value)
      const cur = prefer || sortedConversations.value[0]
      currentId.value = cur.id
      messages.value = cur.messages
      saveCurrentId()
    } else {
      currentId.value = null
      messages.value = []
      saveCurrentId()
    }
  }

  /** 登出：回到本机缓存快照（不自动清本机） */
  function hydrateGuestFromLocal() {
    setCloudSync(false)
    hydrateFromLocal()
  }

  return {
    conversations,
    currentId,
    messages,
    sortedConversations,
    cloudSync,
    setCloudSync,
    saveConversation,
    newConversation,
    switchConversation,
    deleteConversation,
    hydrateFromLocal,
    hydrateFromCloudList,
    hydrateGuestFromLocal,
    deriveTitle,
    genId,
  }
}
