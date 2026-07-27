/**
 * 游客会话仓库：localStorage。
 * Phase 2 将增加 apiConversationsRepo，接口保持类似。
 */

import { LS, lsGetJson, lsSetJson, lsGetRaw, lsSetRaw, lsRemove } from '../api/localStore.js'

export function listConversations() {
  const raw = lsGetJson(LS.CONVERSATIONS, [])
  return Array.isArray(raw) ? raw : []
}

export function saveConversations(list) {
  lsSetJson(LS.CONVERSATIONS, list || [])
}

export function getCurrentId() {
  return lsGetRaw(LS.CURRENT_ID) || null
}

export function setCurrentId(id) {
  lsSetRaw(LS.CURRENT_ID, id || '')
}

/** 旧版单段对话迁移 */
export function takeLegacyMessages() {
  const raw = lsGetRaw(LS.MESSAGES_LEGACY)
  if (!raw) return null
  try {
    const msgs = JSON.parse(raw)
    lsRemove(LS.MESSAGES_LEGACY)
    return Array.isArray(msgs) ? msgs : null
  } catch {
    lsRemove(LS.MESSAGES_LEGACY)
    return null
  }
}
