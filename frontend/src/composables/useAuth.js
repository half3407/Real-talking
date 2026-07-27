/**
 * 账号：注册 / 登录 / 登出 / token。
 * 游客模式：无 token，数据走 local repo。
 */

import { ref, computed } from 'vue'
import { LS, lsGetRaw, lsSetRaw, lsRemove, lsGetJson } from '../api/localStore.js'
import { apiFetch, apiGetJson, apiPostJson } from '../api/client.js'

export function useAuth() {
  const token = ref(lsGetRaw(LS.TOKEN) || '')
  const user = ref(null)
  const authOpen = ref(false)
  /** login | register */
  const authMode = ref('login')
  const authUsername = ref('')
  const authPassword = ref('')
  const authError = ref('')
  const authBusy = ref(false)
  /** 登录后是否弹出「导入本机数据」 */
  const importPromptOpen = ref(false)

  const isLoggedIn = computed(() => !!token.value && !!user.value)

  function setToken(t) {
    token.value = t || ''
    if (t) lsSetRaw(LS.TOKEN, t)
    else lsRemove(LS.TOKEN)
  }

  async function refreshMe() {
    if (!token.value) {
      user.value = null
      return null
    }
    try {
      const me = await apiGetJson('/api/auth/me')
      user.value = me
      return me
    } catch {
      setToken('')
      user.value = null
      return null
    }
  }

  function openAuth(mode = 'login') {
    authMode.value = mode
    authError.value = ''
    authPassword.value = ''
    authOpen.value = true
  }

  function closeAuth() {
    authOpen.value = false
    authError.value = ''
    authBusy.value = false
  }

  async function submitAuth() {
    authError.value = ''
    const username = authUsername.value.trim()
    const password = authPassword.value
    if (username.length < 3) {
      authError.value = '用户名至少 3 位'
      return null
    }
    if (password.length < 6) {
      authError.value = '密码至少 6 位'
      return null
    }
    authBusy.value = true
    try {
      const path =
        authMode.value === 'register' ? '/api/auth/register' : '/api/auth/login'
      const res = await apiFetch(path, {
        method: 'POST',
        json: { username, password },
      })
      const data = await res.json().catch(() => ({}))
      if (!res.ok) {
        authError.value = data.detail || `失败 ${res.status}`
        if (Array.isArray(data.detail)) {
          authError.value = data.detail.map((d) => d.msg || d).join('; ')
        }
        return null
      }
      setToken(data.access_token)
      user.value = data.user
      closeAuth()
      return data
    } catch (e) {
      authError.value = e.message || '网络错误'
      return null
    } finally {
      authBusy.value = false
    }
  }

  function logout() {
    setToken('')
    user.value = null
    importPromptOpen.value = false
  }

  /** 本机是否有可导入的游客数据 */
  function hasLocalGuestData() {
    const conv = lsGetJson(LS.CONVERSATIONS, [])
    const mem = lsGetJson(LS.MEMORY_ITEMS, [])
    return (Array.isArray(conv) && conv.length > 0) || (Array.isArray(mem) && mem.length > 0)
  }

  /**
   * 导入本机游客数据到当前账号
   * @param {'merge'|'replace'} mode
   */
  async function importLocalData(mode = 'merge') {
    const conversations = lsGetJson(LS.CONVERSATIONS, [])
    const memory_items = lsGetJson(LS.MEMORY_ITEMS, [])
    const memory_enabled = lsGetRaw(LS.MEMORY_ENABLED) === '1'
    const data = await apiPostJson('/api/me/import-local', {
      conversations: Array.isArray(conversations) ? conversations : [],
      memory_items: Array.isArray(memory_items) ? memory_items : [],
      memory_enabled,
      mode,
    })
    importPromptOpen.value = false
    return data
  }

  return {
    token,
    user,
    isLoggedIn,
    authOpen,
    authMode,
    authUsername,
    authPassword,
    authError,
    authBusy,
    importPromptOpen,
    openAuth,
    closeAuth,
    submitAuth,
    logout,
    refreshMe,
    hasLocalGuestData,
    importLocalData,
    setToken,
  }
}
