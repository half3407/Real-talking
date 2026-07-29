/**
 * 用户形象：显示名 + 预设像素头像（1～30）。
 * 游客：localStorage；登录：/api/me/profile
 */

import { ref, computed } from 'vue'
import { LS, lsGetRaw, lsSetRaw } from '../api/localStore.js'
import { apiGetJson, apiPutJson } from '../api/client.js'

const AVATAR_MIN = 1
const AVATAR_MAX = 30
const NAME_MAX = 24

/** @type {import('vue').Ref<Array<{id:number,file:string,name:string}>>} */
const catalog = ref([])

export function avatarUrl(avatarId) {
  const id = clampAvatarId(avatarId)
  const n = String(id).padStart(2, '0')
  return `/avatars/${n}.jpg`
}

export function clampAvatarId(id) {
  let n = parseInt(id, 10)
  if (Number.isNaN(n) || n < AVATAR_MIN) n = AVATAR_MIN
  if (n > AVATAR_MAX) n = AVATAR_MAX
  return n
}

export function useProfile() {
  const displayName = ref(lsGetRaw(LS.DISPLAY_NAME) || '我')
  const avatarId = ref(clampAvatarId(lsGetRaw(LS.AVATAR_ID) || '1'))
  const profileOpen = ref(false)
  /** 编辑中的草稿（打开个人中心时复制） */
  const draftName = ref(displayName.value)
  const draftAvatarId = ref(avatarId.value)
  const profileBusy = ref(false)
  const profileError = ref('')

  const avatarSrc = computed(() => avatarUrl(avatarId.value))
  const draftAvatarSrc = computed(() => avatarUrl(draftAvatarId.value))

  async function loadCatalog() {
    if (catalog.value.length) return catalog.value
    try {
      const res = await fetch('/avatars/catalog.json')
      const data = await res.json()
      catalog.value = Array.isArray(data) ? data : []
    } catch {
      catalog.value = []
      for (let i = AVATAR_MIN; i <= AVATAR_MAX; i++) {
        catalog.value.push({
          id: i,
          file: `${String(i).padStart(2, '0')}.jpg`,
          name: `头像 ${i}`,
        })
      }
    }
    return catalog.value
  }

  function saveLocal() {
    lsSetRaw(LS.DISPLAY_NAME, displayName.value || '我')
    lsSetRaw(LS.AVATAR_ID, String(avatarId.value))
  }

  function applyProfile({ display_name, avatar_id }) {
    if (display_name != null && String(display_name).trim()) {
      displayName.value = String(display_name).trim().slice(0, NAME_MAX)
    }
    if (avatar_id != null) {
      avatarId.value = clampAvatarId(avatar_id)
    }
    saveLocal()
  }

  /** 登录后用服务端资料覆盖 */
  function hydrateFromUser(user) {
    if (!user) return
    applyProfile({
      display_name: user.display_name || user.username || '我',
      avatar_id: user.avatar_id ?? 1,
    })
  }

  /** 登出：保留本机缓存的形象（可不重置） */
  function openProfile() {
    draftName.value = displayName.value
    draftAvatarId.value = avatarId.value
    profileError.value = ''
    profileOpen.value = true
    loadCatalog()
  }

  function closeProfile() {
    profileOpen.value = false
    profileError.value = ''
    profileBusy.value = false
  }

  /**
   * @param {{ isLoggedIn: boolean }} opts
   */
  async function saveProfile({ isLoggedIn }) {
    const name = (draftName.value || '').trim() || '我'
    if (name.length > NAME_MAX) {
      profileError.value = `名字最多 ${NAME_MAX} 字`
      return false
    }
    const aid = clampAvatarId(draftAvatarId.value)
    profileBusy.value = true
    profileError.value = ''
    try {
      if (isLoggedIn) {
        const prof = await apiPutJson('/api/me/profile', {
          display_name: name,
          avatar_id: aid,
        })
        applyProfile(prof)
      } else {
        displayName.value = name.slice(0, NAME_MAX)
        avatarId.value = aid
        saveLocal()
      }
      closeProfile()
      return true
    } catch (e) {
      profileError.value = e.message || '保存失败'
      return false
    } finally {
      profileBusy.value = false
    }
  }

  return {
    AVATAR_MIN,
    AVATAR_MAX,
    NAME_MAX,
    catalog,
    displayName,
    avatarId,
    avatarSrc,
    draftName,
    draftAvatarId,
    draftAvatarSrc,
    profileOpen,
    profileBusy,
    profileError,
    loadCatalog,
    openProfile,
    closeProfile,
    saveProfile,
    hydrateFromUser,
    applyProfile,
    avatarUrl,
  }
}
