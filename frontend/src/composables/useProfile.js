/**
 * 用户形象：显示名 + 预设像素头像（1～50）。
 * 游客：localStorage；登录：/api/me/profile
 */

import { ref, computed } from 'vue'
import { apiPutJson } from '../api/client.js'

const AVATAR_MIN = 1
const AVATAR_MAX = 50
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

export function useProfile(workspace) {
  const { scope, data, commit } = workspace
  const displayName = computed(() => data.value.profile.display_name)
  const avatarId = computed(() => data.value.profile.avatar_id)
  const profileOpen = ref(false)
  /** 编辑中的草稿（打开个人中心时复制） */
  const draftName = ref(displayName.value)
  const draftAvatarId = ref(avatarId.value)
  const profileBusy = ref(false)
  const profileError = ref('')
  const profileWrites = new Map()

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

  function applyProfile({ display_name, avatar_id }) {
    data.value.profile = {
      display_name: String(display_name || '').trim().slice(0, NAME_MAX) || displayName.value,
      avatar_id: avatar_id == null ? avatarId.value : clampAvatarId(avatar_id),
    }
    commit()
  }

  /** 登录后用服务端资料覆盖 */
  function hydrateFromUser(user) {
    if (!user) return
    applyProfile({
      display_name: user.display_name || user.username || '我',
      avatar_id: user.avatar_id ?? 1,
    })
  }

  function openProfile() {
    if (!scope.value || profileBusy.value) return
    draftName.value = displayName.value
    draftAvatarId.value = avatarId.value
    profileError.value = ''
    profileOpen.value = true
    loadCatalog()
  }

  function closeProfile() {
    if (profileBusy.value) return
    resetProfilePanel()
  }

  function resetProfilePanel() {
    profileOpen.value = false
    profileError.value = ''
    profileBusy.value = false
    draftName.value = displayName.value
    draftAvatarId.value = avatarId.value
  }

  async function saveProfile() {
    const session = scope.value
    if (!session || profileBusy.value) return false
    const name = (draftName.value || '').trim() || '我'
    if (name.length > NAME_MAX) {
      profileError.value = `名字最多 ${NAME_MAX} 字`
      return false
    }
    const aid = clampAvatarId(draftAvatarId.value)
    profileBusy.value = true
    profileError.value = ''
    try {
      if (session.token) {
        const previous = profileWrites.get(session.key)
        const write = Promise.resolve(previous).catch(() => {}).then(() => {
          if (scope.value !== session) return null
          return apiPutJson('/api/me/profile', {
            display_name: name,
            avatar_id: aid,
          }, { token: session.token })
        }).finally(() => {
          if (profileWrites.get(session.key) === write) profileWrites.delete(session.key)
        })
        profileWrites.set(session.key, write)
        const prof = await write
        if (!prof || scope.value !== session) return false
        applyProfile(prof)
      } else {
        applyProfile({ display_name: name, avatar_id: aid })
      }
      resetProfilePanel()
      return true
    } catch (e) {
      if (scope.value === session) {
        profileError.value = e instanceof TypeError ? '连接失败，请检查网络后重试。' : e.message || '保存失败'
      }
      return false
    } finally {
      if (scope.value === session) profileBusy.value = false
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
    resetProfilePanel,
    saveProfile,
    hydrateFromUser,
    applyProfile,
    avatarUrl,
  }
}
