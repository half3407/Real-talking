export const LS = {
  API_KEY: 'rt_api_key',
  MESSAGES_LEGACY: 'rt_messages',
  TOKEN: 'rt_token',
}

export function genId() {
  return globalThis.crypto?.randomUUID?.() ||
    Date.now().toString(36) + Math.random().toString(36).slice(2, 12)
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
    return true
  } catch {
    return false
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
