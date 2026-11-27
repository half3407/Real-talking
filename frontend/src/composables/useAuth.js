import { ref, computed } from 'vue'
import { LS, lsGetRaw, lsSetRaw, lsRemove } from '../api/localStore.js'
import { apiFetch, apiGetJson } from '../api/client.js'

export function useAuth() {
  const token = ref(lsGetRaw(LS.TOKEN) || '')
  const user = ref(null)
  const authOpen = ref(false)
  const authMode = ref('login')
  const authUsername = ref('')
  const authPassword = ref('')
  const authError = ref('')
  const authBusy = ref(false)
  const restoreState = ref(token.value ? 'restoring' : 'guest')
  const authStorageError = ref('')
  let authRequest

  const isLoggedIn = computed(() => !!token.value && !!user.value)

  function saveToken() {
    const ok = token.value ? lsSetRaw(LS.TOKEN, token.value) : lsRemove(LS.TOKEN)
    authStorageError.value = ok ? '' : token.value
      ? '浏览器无法记住登录，刷新后可能需要重新登录。'
      : '浏览器无法清除登录凭据，刷新前请重试。'
  }

  async function refreshMe() {
    if (!token.value || authRequest) return null
    const request = new AbortController()
    authRequest = request
    restoreState.value = 'restoring'
    try {
      const me = await apiGetJson('/api/auth/me', { token: token.value, signal: request.signal })
      if (authRequest !== request) return null
      if (!me?.id) throw new Error('账号资料格式有误')
      user.value = me
      restoreState.value = 'verified'
      return me
    } catch (error) {
      if (authRequest !== request) return null
      if ([401, 403, 404].includes(error.status)) {
        token.value = ''
        user.value = null
        saveToken()
        restoreState.value = 'guest'
      } else {
        restoreState.value = 'failed'
      }
      return null
    } finally {
      if (authRequest === request) authRequest = undefined
    }
  }

  function openAuth(mode = 'login') {
    authMode.value = mode
    authError.value = ''
    authPassword.value = ''
    authOpen.value = true
  }

  function closeAuth() {
    authRequest?.abort()
    authRequest = undefined
    authOpen.value = false
    authError.value = ''
    authBusy.value = false
    authPassword.value = ''
  }

  async function submitAuth() {
    if (authRequest || token.value) return null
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

    const request = new AbortController()
    authRequest = request
    authBusy.value = true
    try {
      const path = authMode.value === 'register' ? '/api/auth/register' : '/api/auth/login'
      const res = await apiFetch(path, {
        method: 'POST',
        signal: request.signal,
        json: { username, password },
      })
      const data = await res.json().catch(() => ({}))
      if (authRequest !== request) return null
      if (!res.ok) {
        authError.value = Array.isArray(data.detail)
          ? data.detail.map((item) => item.msg).join('，')
          : data.detail || `登录请求失败（HTTP ${res.status}）`
        return null
      }
      if (!data.access_token || !data.user?.id) throw new Error('账号资料格式有误')
      token.value = data.access_token
      saveToken()
      user.value = data.user
      restoreState.value = 'verified'
      authRequest = undefined
      closeAuth()
      return data
    } catch (error) {
      if (authRequest === request) {
        authError.value = error instanceof TypeError ? '连接失败，请检查网络后重试。' : error.message
      }
      return null
    } finally {
      if (authRequest === request) {
        authRequest = undefined
        authBusy.value = false
      }
    }
  }

  function logout() {
    closeAuth()
    token.value = ''
    saveToken()
    user.value = null
    restoreState.value = 'guest'
  }

  return { token, user, isLoggedIn, authOpen, authMode, authUsername, authPassword, authError,
    authBusy, restoreState, authStorageError, openAuth, closeAuth, submitAuth, logout, refreshMe, saveToken }
}
