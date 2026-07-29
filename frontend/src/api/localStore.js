/**
 * localStorage 读写收口（游客态真源）。
 * 账号上线后：登录态走 API repo，此处仅服务游客与 token/key 等本机项。
 */

export const LS = {
  API_KEY: 'rt_api_key',
  CONVERSATIONS: 'rt_conversations',
  CURRENT_ID: 'rt_current_id',
  MESSAGES_LEGACY: 'rt_messages',
  MEMORY_ENABLED: 'rt_memory_enabled',
  MEMORY_ITEMS: 'rt_memory_items',
  TOKEN: 'rt_token',
  DISPLAY_NAME: 'rt_display_name',
  AVATAR_ID: 'rt_avatar_id',
}

/** 短 id，会话 / memory 共用 */
export function genId() {
  return Date.now().toString(36) + Math.random().toString(36).slice(2, 7)
}

export function lsGetRaw(key) {
  try {
    return localStorage.getItem(key)
  } catch {
    return null
  }
}

export function lsSetRaw(key, value) {
  try {
    localStorage.setItem(key, value)
    return true
  } catch (e) {
    console.warn('[localStore] set failed', key, e)
    return false
  }
}

export function lsRemove(key) {
  try {
    localStorage.removeItem(key)
  } catch {
    /* ignore */
  }
}

export function lsGetJson(key, fallback) {
  const raw = lsGetRaw(key)
  if (raw == null || raw === '') return fallback
  try {
    return JSON.parse(raw)
  } catch {
    return fallback
  }
}

export function lsSetJson(key, value) {
  return lsSetRaw(key, JSON.stringify(value))
}
