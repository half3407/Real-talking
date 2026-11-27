import { computed } from 'vue'
import { genId } from '../api/localStore.js'

export function deriveTitle(messages) {
  const firstUser = messages.find((message) => message.role === 'user')
  return String(firstUser?.content || '').replace(/\s+/g, ' ').trim().slice(0, 18) || '新对话'
}

export function useConversations(workspace) {
  const { data, scope, commit } = workspace
  const sortedConversations = computed(() =>
    [...data.value.conversations].sort((a, b) => b.updatedAt - a.updatedAt)
  )
  const currentConversation = computed(() =>
    data.value.conversations.find((conv) => conv.id === data.value.currentId) ||
      sortedConversations.value[0]
  )
  const currentId = computed(() => currentConversation.value?.id ?? null)
  const messages = computed(() => currentConversation.value?.messages ?? [])

  function createConversation() {
    const now = Date.now()
    const id = genId()
    data.value.conversations.unshift({ id, title: '', updatedAt: now, createdAt: now, messages: [] })
    data.value.currentId = id
    return id
  }

  function appendMessage(session, id, message) {
    if (!session || session !== scope.value) return false
    const targetId = id || createConversation()
    const conv = data.value.conversations.find((item) => item.id === targetId)
    if (!conv) return false
    conv.messages.push(message)
    conv.updatedAt = Date.now()
    if (!conv.title) conv.title = deriveTitle(conv.messages)
    commit({ kind: 'upsert', id: conv.id })
    return true
  }

  function newConversation() {
    if (!scope.value || currentConversation.value?.messages.length === 0) return false
    commit({ kind: 'upsert', id: createConversation() })
    return true
  }

  function switchConversation(id) {
    if (id === currentId.value || !data.value.conversations.some((conv) => conv.id === id)) return false
    data.value.currentId = id
    commit()
    return true
  }

  function deleteConversation(id) {
    const index = data.value.conversations.findIndex((conv) => conv.id === id)
    if (index === -1) return false
    const wasCurrent = id === currentId.value
    data.value.conversations.splice(index, 1)
    if (wasCurrent) data.value.currentId = sortedConversations.value[0]?.id ?? null
    commit({ kind: 'delete', id })
    return wasCurrent
  }

  return { currentId, messages, sortedConversations, appendMessage,
    newConversation, switchConversation, deleteConversation }
}
