<script setup>
import { ref, computed, watch, onMounted, onBeforeUnmount, nextTick } from 'vue'
import { LS, lsGetRaw, lsSetRaw } from './api/localStore.js'
import { apiGetJson, apiFetch } from './api/client.js'
import { ReplyError, readChatReply } from './api/chatReply.js'
import { readChatDebug } from './api/chatDebug.js'
import { useConversations } from './composables/useConversations.js'
import { useMemory } from './composables/useMemory.js'
import { useAuth } from './composables/useAuth.js'
import { useProfile, avatarUrl } from './composables/useProfile.js'
import { useWorkspaceSync } from './composables/useWorkspaceSync.js'
import { isContextMessage, usePersonaReply } from './composables/usePersonaReply.js'
import { hasLegacySharedData } from './repos/localWorkspaceRepo.js'
import WorkspaceReview from './components/WorkspaceReview.vue'

// —— 设置: API key 只存在本机,绝不发去后端存库 ——
const apiKey = ref(lsGetRaw(LS.API_KEY) || '')
const baseUrl = 'https://api.deepseek.com/v1'

// 模型:下拉选常用的;选"自定义"时可手填任意 OpenAI 兼容模型名
// DeepSeek 现网模型：v4-flash / v4-pro（deepseek-chat 等旧名已弃用）
const modelSelect = ref('deepseek-v4-flash')
const customModel = ref('')
const model = computed(() =>
  modelSelect.value === '__custom__' ? customModel.value.trim() : modelSelect.value
)

// —— RAG 学习调试（悬浮窗）+ 本轮 hits 缓存 ——
// ragFloatOpen：右下角小窗是否展开（不占主栏高度）
const ragFloatOpen = ref(false)
const lastRagDebug = ref(null)
// 本轮首次检索成功后的 hits；用户再 Enter 或新开/切换对话时清空
const roundRagHits = ref([])
const roundRagQuery = ref('')
/** M2：上一次点卡后端注入的 memory 列表（pick=all|related|diversity） */
const lastMemoryInject = ref(null)
/** 左侧「我」菜单展开 */
const meMenuOpen = ref(false)

function toggleMeMenu() {
  meMenuOpen.value = !meMenuOpen.value
}

function closeMeMenu() {
  meMenuOpen.value = false
}

/** 从「我」菜单打开记忆窗 */
function openMemoryFromMe() {
  closeMeMenu()
  ragFloatOpen.value = false
  memFloatOpen.value = true
}

/** 从「我」菜单打开调试窗 */
function openDebugFromMe() {
  closeMeMenu()
  memFloatOpen.value = false
  ragFloatOpen.value = true
}

function openAuthFromMe(mode) {
  closeMeMenu()
  openAuth(mode)
}

function logoutFromMe() {
  closeMeMenu()
  onLogout()
}

function openProfileFromMe() {
  closeMeMenu()
  openProfile()
}

function clearRoundRagCache() {
  roundRagHits.value = []
  roundRagQuery.value = ''
}

/**
 * 解析后端调试头（X-Rag-Debug JSON）。
 * - RAG tool：mode/hits → roundRagHits
 * - Memory 注入（M2）：memory_inject → lastMemoryInject（本轮 system 里塞了哪些记忆）
 */
function parseRagDebugHeader(res, reply) {
  const { ragQuery } = reply.debug
  const b64 = res.headers.get('X-Rag-Debug')
  if (!b64) {
    lastRagDebug.value = { reason: '响应未提供检索调试信息', skipped: true, hits: [], sentQuery: ragQuery }
    lastMemoryInject.value = null
    return
  }
  try {
    const info = readChatDebug(b64, reply.debug)
    lastRagDebug.value = info
    // M2：本轮 Memory 读路径选取结果（full / related / diversity …）
    lastMemoryInject.value = info.memory_inject || null
    if (info.mode === 'tool_call' && info.hits && info.hits.length) {
      roundRagHits.value = info.hits.map((h) => ({
        score: h.score,
        text: h.text || '',
        source: h.source || '',
      }))
      roundRagQuery.value = info.query || ''
    } else if (ragQuery && info.mode === 'no_tool') {
      // 新用户话 + 模型选择不搜 → 不把上轮资料硬留给后面逻辑混淆；下一人格仍可自己 tool call
      clearRoundRagCache()
    }
  } catch (e) {
    lastRagDebug.value = { reason: '无法读取检索调试信息', skipped: true, hits: [], sentQuery: ragQuery }
    lastMemoryInject.value = null
  }
}

function scoreClass(score) {
  if (score == null) return ''
  if (score >= 0.5) return 'score-hi'
  if (score >= 0.35) return 'score-mid'
  return 'score-lo'
}

/** M2：注入条目的 pick 中文标签 */
function pickLabel(pick) {
  const map = {
    all: '全量',
    related: '相关',
    diversity: '抽样',
    head: '较新',
  }
  return map[pick] || pick || '—'
}

/** 申请单 origin 标签 */
function originLabel(origin) {
  const map = {
    propose: '模型抽取',
    propose_auto: '点卡自动',
    manual: '手动',
  }
  return map[origin] || origin
}


const workspace = useWorkspaceSync()
const { scope, data: workspaceData, phase, issue, syncing, localStatus, canEditMemory,
  needsReview, canResubmit, reviewCloud, hasPending, importPending, importResult } = workspace
const canEdit = computed(() => !!scope.value && !importPending.value)
const canGenerate = computed(() => canEdit.value && phase.value !== 'loading')
const {
  currentId,
  messages,
  sortedConversations,
  appendMessage,
  newConversation: _newConversation,
  switchConversation: _switchConversation,
  deleteConversation: _deleteConversation,
} = useConversations(workspace)
const { activeReply, loading, visibleMessages, startReply, isCurrentReply, finishReply, stopGeneration } =
  usePersonaReply({
    scope, currentId, messages, appendMessage,
    onTargetLost: resetConversationView,
    onFinish() {
      syncSpeakCountsFromMessages()
      if (stick.value) void scrollToBottom()
    },
  })

const {
  memoryEnabled,
  memFloatOpen,
  memoryTab,
  memoryDraft,
  memoryDraftQuote,
  memoryEditingId,
  memoryEditText,
  memoryProposing,
  lastProposeDebug,
  activeMemoryItems,
  pendingMemoryItems,
  archivedMemoryItems,
  rejectedMemoryItems,
  pendingMemoryCount,
  rejectedMemoryCount,
  saveMemoryEnabled,
  memoryFactsForChat,
  addMemoryActive,
  addMemoryPending,
  startEditMemory,
  cancelEditMemory,
  saveEditMemory,
  confirmMemory,
  rejectMemory,
  unrejectMemory,
  confirmAllPending,
  rejectAllPending,
  openPendingPanel,
  archiveMemory,
  restoreMemory,
  deleteMemoryForever,
  proposeMemoriesFromSegment: _proposeMemoriesFromSegment,
  cancelProposal,
  resetMemoryPanel,
} = useMemory(workspace, {
  getApiKey: () => apiKey.value,
  getBaseUrl: () => baseUrl,
  getModel: () => model.value,
  getUserText: () => userTextSinceLastAssistant(),
})

/** 手动「生成本段申请」：强制再抽本段 */
async function proposeMemoriesFromSegment() {
  const result = await _proposeMemoriesFromSegment({ silent: false, force: true })
  if (result.ok) ragFloatOpen.value = false
}

/**
 * 点卡自动：本段有新用户话 + 记忆开关开 → 并行 propose（不挡聊天）。
 * 同一段只自动一次（见 useMemory lastProposedSegHash）。
 */
function maybeAutoProposeOnCardClick(ragQuery) {
  if (!memoryEnabled.value) return
  if (!ragQuery || !String(ragQuery).trim()) return
  if (!apiKey.value || !model.value) return
  // 不 await：与 streamOnePersona 并行
  _proposeMemoriesFromSegment({ silent: true, force: false }).catch(() => {})
}

// —— 账号 ——
const {
  token,
  user,
  isLoggedIn,
  authOpen,
  authMode,
  authUsername,
  authPassword,
  authError,
  authBusy,
  openAuth,
  closeAuth,
  submitAuth,
  logout: _logout,
  refreshMe,
  restoreState,
  authStorageError,
  saveToken,
} = useAuth()

const {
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
  openProfile,
  closeProfile,
  saveProfile,
  hydrateFromUser,
  resetProfilePanel,
} = useProfile(workspace)

const importPromptOpen = ref(false)
const importBusy = ref(false)
const importNotice = ref('')
const reviewOpen = ref(false)
const reviewBusy = ref(false)
const reviewError = ref('')
const draftPickerOpen = ref(false)
const draftOptions = ref([])
const keyStorageError = ref(false)
const legacyShared = hasLegacySharedData()
let offerImport = false

const guestHasData = computed(() => {
  if (!scope.value?.token) return false
  const guest = workspace.guestSnapshot()
  return guest.conversations.some((conv) => conv.messages.length) ||
    !!guest.memory.items.length || guest.memory.memory_enabled
})
const canImport = computed(() =>
  guestHasData.value && phase.value === 'ready' && !issue.value &&
    !hasPending.value && !syncing.value && !importPending.value
)
const canRecoverDraft = computed(() => !!scope.value?.token && phase.value === 'ready' &&
  !hasPending.value && !importPending.value && !syncing.value && !loading.value)

watch(canImport, maybeOfferGuestImport)
watch(importPending, (pending, wasPending) => {
  if (!pending && wasPending && importResult.value) {
    const result = importResult.value
    importNotice.value = `已导入游客数据。会话新增或更新 ${result.conversations_upserted} 条，记忆 ${result.memory_upserted} 条。`
    resetConversationView()
  }
})

function resetConversationView() {
  lastRequestedId.value = null
  lastSkillMenuChoice.value = null
  lastRagDebug.value = null
  lastMemoryInject.value = null
  clearRoundRagCache()
  closePersonaPanel()
  stick.value = true
  syncSpeakCountsFromMessages()
  void scrollToBottom()
}

function selectIdentity(me, offerGuestImport = false) {
  stopGeneration()
  resetMemoryPanel()
  workspace.select(me, me ? token.value : '')
  resetProfilePanel()
  if (me) hydrateFromUser(me)
  importPromptOpen.value = false
  importBusy.value = false
  importNotice.value = ''
  reviewOpen.value = false
  reviewBusy.value = false
  reviewError.value = ''
  draftPickerOpen.value = false
  draftOptions.value = []
  offerImport = offerGuestImport
  ragFloatOpen.value = false
  closeMeMenu()
  input.value = ''
  resetConversationView()
}

async function loadAccount() {
  const session = scope.value
  const previousId = currentId.value
  if (await workspace.load() && scope.value === session) {
    if (currentId.value === previousId) syncSpeakCountsFromMessages()
    else resetConversationView()
    maybeOfferGuestImport()
    void scrollToBottom()
  }
}

function maybeOfferGuestImport() {
  if (!offerImport || !canImport.value) return
  offerImport = false
  importPromptOpen.value = true
}

async function onSubmitAuth() {
  const data = await submitAuth()
  if (!data || token.value !== data.access_token) return
  selectIdentity(data.user, true)
  await loadAccount()
}

function onLogout() {
  stopGeneration()
  _logout()
  selectIdentity(null)
}

async function restoreIdentity() {
  const restoringToken = token.value
  const me = await refreshMe()
  if (me && token.value === restoringToken && user.value?.id === me.id) {
    selectIdentity(me)
    await loadAccount()
  } else if (!scope.value && restoreState.value === 'guest') {
    selectIdentity(null)
  }
}

async function retrySync() {
  if (restoreState.value === 'failed') return restoreIdentity()
  if (phase.value === 'loadFailed') {
    stopGeneration()
    if (localStatus.value === 'failed') workspace.commit()
    return loadAccount()
  }
  await workspace.retry()
  maybeOfferGuestImport()
}

function reloadForSync() {
  window.location.reload()
}

async function openSyncReview() {
  if (reviewBusy.value) return
  const session = scope.value
  stopGeneration()
  cancelProposal()
  reviewOpen.value = true
  reviewBusy.value = true
  reviewError.value = ''
  try {
    await workspace.fetchReview()
  } catch (error) {
    if (scope.value === session) {
      reviewError.value = error.status ? error.message : '无法拉取云端数据，请检查网络后重试。'
    }
  } finally {
    if (scope.value === session) reviewBusy.value = false
  }
}

function resolveSyncReview(choice) {
  if (workspace.resolveReview(choice)) {
    reviewOpen.value = false
    resetConversationView()
  } else if (localStatus.value === 'failed') {
    reviewError.value = '浏览器无法保存处理结果，原有改动仍保留。'
  }
}

function openDraftPicker() {
  closeMeMenu()
  draftOptions.value = workspace.listDrafts()
  draftPickerOpen.value = true
}

async function restoreLocalDraft(id) {
  if (!canRecoverDraft.value) return
  const session = scope.value
  draftPickerOpen.value = false
  cancelProposal()
  if (await workspace.recoverDraft(id) && scope.value === session) resetConversationView()
}

async function onImportLocal(mode) {
  if (!canImport.value || importBusy.value) return
  const session = scope.value
  importBusy.value = true
  stopGeneration()
  cancelProposal()
  importNotice.value = ''
  try {
    const imported = await workspace.importGuest(mode)
    if (scope.value !== session) return
    importPromptOpen.value = false
    if (!imported) {
      importNotice.value = '请先重试云端同步，再导入游客数据。'
      return
    }
  } finally {
    if (scope.value === session) importBusy.value = false
  }
}

const cloudStatus = computed(() => {
  if (restoreState.value === 'restoring') return '正在恢复登录…'
  if (restoreState.value === 'failed') return '暂时无法验证登录，重试或继续以游客身份使用。'
  if (issue.value) return issue.value.message
  if (phase.value === 'loading') return '正在拉取云端数据…'
  if (phase.value === 'loadFailed') return workspaceData.value.refreshAfterImport
    ? '导入已提交，云端快照拉取失败，请重试。'
    : '云端拉取失败，已保留本机数据。'
  if (importPending.value && syncing.value) return '正在同步游客导入…'
  if (syncing.value) return '正在同步到云端…'
  if (hasPending.value) return '本机改动待同步'
  if (phase.value === 'ready') return '云端已同步'
  return ''
})

function toggleMemFloat() {
  memFloatOpen.value = !memFloatOpen.value
  if (memFloatOpen.value) {
    ragFloatOpen.value = false
    meMenuOpen.value = false
  }
}

function toggleRagFloat() {
  ragFloatOpen.value = !ragFloatOpen.value
  if (ragFloatOpen.value) {
    memFloatOpen.value = false
    meMenuOpen.value = false
  }
}

/** 点空白收起记忆/调试浮窗 */
function closeFloatPanels() {
  memFloatOpen.value = false
  ragFloatOpen.value = false
}

// 人格:页面加载时从后端拉列表。点击卡片 = 请这位发言(不再多选排队)
const personas = ref([])           // [{ id, name, emoji, desc }]
// 自「上一条用户消息」以来，各人格被点名次数；>1 时追加「继续深入」指令。
// 按当前对话框 messages 推导（不另存后端）：刷新/切会话可恢复；用户新 Enter 后从 0 计。
const speakCountSinceUser = ref({})  // { gentle: 2, rational: 1 }
const lastRequestedId = ref(null)    // 最近请过谁,卡片高亮用

// 卡片上展示的补充信息(不进 prompt;自我介绍见 LOCAL_OPENERS.intro)
// tags：关键词分行展示，每项前加 ·
const PERSONA_META = {
  gentle:    { title: '糕点店少女', tags: ['共情', '不评判', '挖善意'] },
  // Vito：微处方已改为可选 skill，卡片不写「微小处方」
  rational:  { title: '心理动力学医生', tags: ['结构', '防御', '模式'] },
  detective: { title: '叙事质检', tags: ['细节', '矛盾', '真相'] },
  profit:    { title: '资源顾问', tags: ['时间', '精力', '选项'] },
  qiang:     { title: '过来人', tags: ['大白话', '先损后帮', '落地'] },
  goutou:    { title: '恋爱关系参谋', tags: ['事实', '建议', '停止条件'] },
}
function personaMeta(id) {
  return PERSONA_META[id] || { title: '好友', tags: [] }
}
function personaIntro(id) {
  return (LOCAL_OPENERS[id] && LOCAL_OPENERS[id].intro) || ''
}

/**
 * 卡片悬停/点按浮层（前端预览；后端仍按人格硬挂 skill，未接 skillId）。
 * - 对外不说 skill：个性化叫「结构 / 参谋流程 / 绝活…」
 * - skills[] 与 backend PERSONA_SKILLS 对齐；空数组 = 无人设专项流程
 */
const PERSONA_PANEL = {
  gentle: {
    skillWord: '绝活',
    guide:
      '小暖暂时没有固定「流程」哦，就是想陪你聊聊。写好日记后点卡片就好～',
    skills: [],
  },
  rational: {
    skillWord: '绝活',
    guide:
      '下面是可选的诊疗结构；想先随便聊，点卡片本身就好。悬停可看可选方式。',
    skills: [
      {
        id: 'vito_clinical_three_steps',
        blurb: '为你找归因、溯根源、开一剂微处方',
      },
    ],
  },
  detective: {
    skillWord: '绝招',
    guide:
      '本探长暂时没有额外套装流程——案卷够了直接点卡，我拆矛盾、追省略。',
    skills: [],
  },
  profit: {
    skillWord: '绝活',
    guide:
      '暂无固定模板简报。把处境摊开后点卡片，我做选项与仓位表。',
    skills: [],
  },
  qiang: {
    skillWord: '套路',
    guide:
      '强哥这儿暂时没整花活套路，有事直说。写完点卡，先损两句再给实招。',
    skills: [],
  },
  goutou: {
    skillWord: '绝招',
    guide:
      '下面是可选的参谋流程；想先唠两句，点卡片本身就好。',
    skills: [
      {
        id: 'goutou_relationship_counsel',
        blurb: '接情绪、拆事实、给一步可做的招',
      },
    ],
  },
}

const PANEL_LEAVE_MS = 500
/** 当前展开浮层的人格 id */
const panelOpenId = ref(null)
let panelLeaveTimer = null
/** 预览：最近一次选择 { personaId, skillId: string|null }；null=点卡不挂流程 */
const lastSkillMenuChoice = ref(null)

function personaPanel(personaId) {
  return (
    PERSONA_PANEL[personaId] || {
      skillWord: '绝活',
      guide: '写好日记后点卡片就可以聊。',
      skills: [],
    }
  )
}

function skillCount(personaId) {
  const sk = personaPanel(personaId).skills
  return sk && sk.length ? sk.length : 0
}

/** 角标：有 x 套绝活/绝招/套路 */
function skillBadgeText(personaId) {
  const n = skillCount(personaId)
  if (!n) return ''
  const word = personaPanel(personaId).skillWord || '绝活'
  return `有${n}套${word}`
}

function isCoarsePointer() {
  try {
    return window.matchMedia('(pointer: coarse)').matches
  } catch {
    return false
  }
}

function openPersonaPanel(personaId) {
  if (panelLeaveTimer) {
    clearTimeout(panelLeaveTimer)
    panelLeaveTimer = null
  }
  panelOpenId.value = personaId
}

function scheduleClosePersonaPanel(personaId) {
  if (panelLeaveTimer) clearTimeout(panelLeaveTimer)
  panelLeaveTimer = setTimeout(() => {
    if (panelOpenId.value === personaId) panelOpenId.value = null
    panelLeaveTimer = null
  }, PANEL_LEAVE_MS)
}

function closePersonaPanel() {
  if (panelLeaveTimer) {
    clearTimeout(panelLeaveTimer)
    panelLeaveTimer = null
  }
  panelOpenId.value = null
}

function onPersonaSlotEnter(personaId) {
  // 触屏靠点按打开，不跟鼠标假悬停
  if (isCoarsePointer()) return
  openPersonaPanel(personaId)
}

function onPersonaSlotLeave(personaId) {
  if (isCoarsePointer()) return
  scheduleClosePersonaPanel(personaId)
}

/**
 * 点卡：
 * - 无用户日记 → 本地开场
 * - 桌面 → 不挂 skill 直接请求
 * - 触屏 → 第一次只打开浮层；浮层已开再点 = 不挂 skill 请求
 */
function onPersonaCardClick(personaId) {
  if (loading.value) return
  const hasUserMessage = messages.value.some(m => m.role === 'user')
  if (!hasUserMessage) {
    closePersonaPanel()
    lastSkillMenuChoice.value = { personaId, skillId: null }
    requestPersona(personaId, { skillId: null })
    return
  }
  if (isCoarsePointer()) {
    if (panelOpenId.value !== personaId) {
      openPersonaPanel(personaId)
      lastRequestedId.value = personaId
      return
    }
    closePersonaPanel()
    lastSkillMenuChoice.value = { personaId, skillId: null }
    requestPersona(personaId, { skillId: null })
    return
  }
  closePersonaPanel()
  lastSkillMenuChoice.value = { personaId, skillId: null }
  requestPersona(personaId, { skillId: null })
}

/** 浮层里点某一方式（单选即发；多选提交见笔记「未来」） */
function pickSkillFromPanel(personaId, skillId) {
  if (loading.value) return
  if (!messages.value.some(m => m.role === 'user')) return
  lastSkillMenuChoice.value = { personaId, skillId }
  closePersonaPanel()
  requestPersona(personaId, { skillId })
}

/** 从当前 messages 重算角标：只统计「最后一条 user 之后」的 assistant（按 persona.id） */
function syncSpeakCountsFromMessages() {
  const msgs = messages.value || []
  let lastUser = -1
  for (let i = msgs.length - 1; i >= 0; i--) {
    if (msgs[i].role === 'user') {
      lastUser = i
      break
    }
  }
  const counts = {}
  if (lastUser >= 0) {
    for (let i = lastUser + 1; i < msgs.length; i++) {
      const m = msgs[i]
      // localOnly：空 key / 错 key 等人设提示，不计入「继续深入」角标
      if (!isContextMessage(m)) continue
      const pid = m.role === 'assistant' && m.persona && m.persona.id
      if (pid) counts[pid] = (counts[pid] || 0) + 1
    }
  }
  speakCountSinceUser.value = counts
}

function resetSpeakCounts() {
  speakCountSinceUser.value = {}
}

const input = ref('')
// messages / loading 已由 useConversations + 上方 loading 提供
const chatBox = ref(null)
const stick = ref(true)   // 是否"粘"在底部自动跟随;用户往上翻时变 false

// 空会话点卡片:不调 DeepSeek。intro 留给以后卡片旁展示;聊天气泡只随机一条 lines(每人 10 条)
const LOCAL_OPENERS = {
  gentle: {
    // 小暖 · 十六岁、步行街糕点店
    intro: '我是小暖，十六岁，常在家里的糕点店帮忙。说话轻轻的，想先听你把心里话写下来。',
    lines: [
      '嗯嗯，小暖在这里哦。今天心里装了什么，想慢慢说给我听吗？不用一次讲完，想到哪写到哪就好呀。',
      '你好呀。店里刚出炉的味道好像还在——小暖也可以安安静静陪你坐一会儿。有想说的写下来，写完再点我。',
      '没关系哦，不知道从哪开口也很正常。先写一句「我今天有点累」也完全可以。小暖在听呢。',
      '小暖在哦。你要是愿意，就像跟邻家朋友讲今天发生的事一样，写给我看吧。',
      '外面步行街好热闹，这里可以安静一点。你想从哪一段开始写都可以，小暖不会催你。',
      '如果现在只想吐槽一点点，也没关系。先丢一行字上来，我们再一点点展开，好不好？',
      '你不用把自己讲得很完整。碎片、情绪、名字记不清的人……写下来就行，小暖会接着听。',
      '嗯，小暖在。写完日记再点我一次，我会认真看完再回你，不着急给大道理哦。',
      '有时候心里乱，是因为话还堵着。先让它们跑到纸上（屏幕上）吧，小暖在这边等你。',
      '嗨。今天有没有一件小事，让你开心或难受了一下？写给小暖，我们从那件小事聊起也很好呀。',
    ],
  },
  rational: {
    // Dr. Vito · 心理动力学医生（不抢军师话术）
    intro: 'Dr.Vito。看防御与重复模式，可开微小处方。恋爱怎么回消息——那是军师的活。',
    lines: [
      '你好。把最近反复卡住的事摊开即可，不必工整。写完点我，我们看结构，不聊鸡汤。',
      '我在。先写一件具体的事，或一种反复出现的感受与你事后怎么解释自己。',
      '若你只是难受，也先写下来；我会登记情绪，再问材料。准备好被分析时点我。',
      '请尽量写「发生了什么」而不只是「我好难受」。细节越多，归因越稳。',
      '时间线很有用：起因、你的反应、你对自己说的那句话。写完再点卡片。',
      '恋爱话术、止损剧本可以去点狗头军师。我这边专注：你内在在重复什么。',
      '不急着给大结论。片段、矛盾、说不出口的半句——丢进来就行。',
      '今天从材料开始：谁、情境、你做了什么、你事后如何评价自己。',
      '沉默可以。分析需要文本。草稿进输入框并发送后，再点这张卡。',
      '……我在。你准备好被认真对待时开始写。完整优先于完美。',
    ],
  },
  detective: {
    // 毛探长 · 叙事质检（气质参考毛利小五郎，非版权角色）
    intro: '毛探长。查的是你讲给自己听的故事：矛盾、省略、对不上的地方。',
    lines: [
      '咳咳，人呢？先把案发经过写清楚：发生了什么、你做了什么、你得出什么结论。写完点我，我找缝。',
      '空案卷本探长也没辙。留下时间线、人物，还有你想用「没什么」糊弄过去的那句。',
      '自相矛盾没关系——写下来正好拆。先倒材料，再点卡片。',
      '别急着给自己盖章「我就是不行」。先写可核对的事实：次数、原话、谁先联系。',
      '从最近一次冲突或决定写起。材料到位，本探长再标哪儿对不上。',
      '「就那样」？展开。否则我只能问：缺口在哪、诱因是什么？',
      '我不写安慰长文，会登记你的情绪标签，然后追材料。想被哄先找小暖。',
      '案卷可以乱，不能空。想到哪写到哪，写完点我。',
      '要是你在跟自己抬杠，正反论点都写上——对不上的地方，就是突破口。',
      '准备好了就输入。本探长读字，不读空气。',
    ],
  },
  profit: {
    // Mercer · 资源与决策（不主打恋爱话术）
    intro: 'Mercer。时间精力注意力都是仓位。选项标收益与风险；不写情话剧本。',
    lines: [
      '说。把处境当一页简报：你在耗什么、想守住什么。写完点我，我做选项表。',
      '空盘没法报价。成本与诉求先打出来——乱也行。齐了点这张卡。',
      '用三条写：已投入（沉没）、当前每周损耗、你真正想最大化的目标。',
      '关系议题可以谈互惠与止损的资源含义；「这句怎么回」去点狗头军师。',
      '别只从愧疚起笔。从「继续 / 观察 / 降级」的收益风险起笔也行。',
      '有数字写数字，没数字写频率和时长。可比较比漂亮重要。',
      '最近三周注意力主要砸在哪？写清楚，我帮你看仓位是否偏科。',
      'A/B 还没成形也没关系。先写卡住的决策点，我来拆选项。',
      '我不会先哄你。简报摊开后，再决定要不要买我这页分析。',
      '材料齐了点我。短句、直接，不绕情绪远路。',
    ],
  },
  qiang: {
    // 强哥
    intro: '叫我强哥就成。走过南闯过北，嘴上带刺，真出事了不会跟你贫。专治想太多和矫情。',
    lines: [
      '哟，来了？别站着干愣，有啥糟心事先打字打出来。打完再点哥，哥再损你两句——顺便给实招。',
      '空着聊天框让我看空气啊？先把事写明白，别整那些虚的。写完点我这张破脸。',
      '嗐，你要我说吧：嘴笨也行，想到哪写哪。哥又不收挂号费。材料齐了点卡片，咱唠。',
      '别整文艺腔，先说人话：跟谁掰了、工作咋了、还是自己跟自己较劲？写出来。',
      '想太多的人我见多了。你先把「你到底卡在哪一步」写清楚，再听哥一句。',
      '先别问人生意义，问今晚吃啥也行——不过你要聊正事，就把正事打全乎了再点我。',
      '矫情可以，但得有素材。把经过写上，哥才知道损你哪句、帮你哪步。',
      '老弟老妹儿，别等灵感。想到一句发一句，发完再点强哥。',
      '真要哭也行，先写。写完点我；要是大事，哥也不跟你贫。',
      '听哥的：先输出，再分析。键盘给你，哥在这。',
    ],
  },
  goutou: {
    // 狗头军师 · 恋爱/关系参谋
    intro: '狗头军师。恋爱与关系参谋：先接情绪，再拆事实，给能做的下一步和何时该停。',
    lines: [
      '在。先把局面摊开：你是谁、对方是谁、最近三件关键互动、你想推进还是止损。写完点我，我们拆事实再谈招。',
      '别先问「TA到底喜不喜欢我」——先写可观察的：谁主动、谁兑现、你投入了什么。材料齐了点卡片。',
      '只想问「这句怎么回」也行：把对方原话和你的关系阶段写上，我先给一条能直接发的。',
      '暧昧、已读不回、吵架、投入不对等……选一个主问题写清楚。我不会替你读心，会帮你看互惠。',
      '高情绪时先别连发。把此刻最想发出去的那句打在这儿（先别真发），我们一起看风险。',
      '可以写得很乱。我来分成：事实、推测、未知，再给一个首选动作和观察窗口。',
      '如果你已经决定要退出或降温，也直说——军师不硬推销「再冲一把」。',
      '多人纠结？分开写对象代号和你各自付出的，别混成一锅。写完点我。',
      '安全优先：有暴力、跟踪、胁迫苗头先写出来，我们不走「怎么赢回」那条歪路。',
      '准备好了就输入。我站你这边，但站的是你的边界和选择权，不是「一定要得到某个人」。',
    ],
  },
}

function pickLocalOpener(personaId) {
  const pack = LOCAL_OPENERS[personaId]
  if (!pack || !pack.lines || !pack.lines.length) {
    return '我在这儿。你可以先把心里话写下来，写完再点我一次，我会认真回你。'
  }
  // 气泡里只发邀请语，避免每次重复自我介绍（intro 留给以后 UI）
  return pack.lines[Math.floor(Math.random() * pack.lines.length)]
}

// 空 key / 错 key：不弹窗，用人设口吻随机一句（与本地开场同模式；不调模型）
const KEY_ISSUE_LINES = {
  empty: {
    gentle: [
      '诶……上面的 API key 好像还空着哦。小暖这边连不上云端呢，填好钥匙再点我一次好不好？',
      '小暖想回你，可是钥匙格子还是空的。填上 DeepSeek 的 key（只存在你本机），再点小暖呀。',
      '嗯……没有 key 的话，小暖只能在门口张望，进不去模型那边。先填一下再叫我哦。',
      '别急，先把页面上方的 API key 填上。填好再点我，小暖就能认真听你说话啦。',
      '钥匙还没放进来呢。不着急，填完再点卡片，小暖在这儿等你。',
    ],
    rational: [
      '无法建立模型会话：API key 为空。请在上方输入框填写后，再点本卡。',
      '缺少鉴权凭据。把 DeepSeek API key 填入页面顶部（仅存本机），然后重新点我。',
      '材料我可以看，但没有 key 就没有推理通道。先补 key，再点卡片。',
      '当前配置不完整：api_key 未设置。这不是分析问题，是接入问题。',
      '……先把钥匙放好。空 key 时我不会假装已经连上模型。',
    ],
    detective: [
      '咳，案卷齐了钥匙没齐。上方 API key 空着，本探长连线都拨不出去。',
      '缺证物：API key。填上再点我，否则只能干瞪眼，拆不了你的叙事。',
      '注意这个细节——密钥栏是空的。先补齐，再叫本探长出马。',
      '线索在你日记里，通道在 key 里。key 空着，这边结案无能。',
      '别急着讲案情：先把 DeepSeek 的 key 填进上面那格，再点这张卡。',
    ],
    profit: [
      '通道未报价：API key 为空。先填 key，再买这页分析。',
      '空凭据 = 零吞吐量。上方填入 API key 后重试本卡。',
      '资源位还在，模型链路断着。key 是启动成本，先付这一格。',
      '配置缺项：api_key。补齐再点，否则没有输出仓位可分配。',
      '简报可以写，推理要 key。填好顶部密钥，再点 Mercer。',
    ],
    qiang: [
      '哟，钥匙呢？上面 API key 空着让哥对着空气输出啊？先填上再点。',
      '没 key 哥也叫不来云端那帮子。把 DeepSeek 钥匙填好，再戳哥这张脸。',
      '先办事：页面顶上那格填 key。填完再点，哥才开聊，别整虚的。',
      '空着密钥栏点我？成心的吧。填上再来，哥等着损你——顺便给实招。',
      '听哥一句：先把 API key 填了。本机存着不外传，填完再点强哥。',
    ],
    goutou: [
      '参谋在，但线路没通：上方 API key 还是空的。填好再点我，我们再拆局面。',
      '先别急着要招。密钥空着我调不动模型——补上 DeepSeek key，再点军师。',
      '材料你写了，通道你还没开。页面顶部填 key（只存本机），然后重点这张卡。',
      '空 key = 我只能干站着。先完成接入这一步，再谈怎么回消息、要不要止损。',
      '安全提醒：key 只在你浏览器。现在缺的是「填上它」，不是关系策略。',
    ],
  },
  bad: {
    gentle: [
      '唔……小暖连上去了，可是钥匙好像不对，被云端婉拒了。检查一下 API key 是不是填错、过期了呀？',
      '模型那边说「认不出这把钥匙」。你看看上面的 key 复制完整了没，改好再点小暖一次哦。',
      '不是你的话有问题啦——是鉴权没过。换一份有效的 DeepSeek key，小暖就能回来听你说。',
      '连线失败：key 无效。别难过，改对密钥再点我，日记还在，小暖也在。',
      '嗯，通道被拦住了。多半是 API key 写错了。填对再叫我，好不好？',
    ],
    rational: [
      '上游拒绝会话：API key 无效或无权。请核对顶部密钥后重试，无需重写日记。',
      '鉴权失败（常见 401）。更正 DeepSeek API key，再点本卡即可继续分析。',
      '不是你的材料不够，是凭据不被接受。修正 key，结构分析才能继续。',
      '模型接口返回认证错误。检查 key 是否完整、是否仍有效，然后重新点我。',
      '……接入被拒。先处理 key，再谈防御与模式。',
    ],
    detective: [
      '哼，线拨通了，对面说钥匙不对。401 那种。检查 API key，别让假钥匙浪费时间。',
      '案情还在，通道被拒。重点怀疑：key 复制漏字、用了旧 key、或权限不够。',
      '鉴权破绽比叙事破绽还好查——把上面的 key 核对一遍，再点本探长。',
      '对方不认这串密钥。换有效 key 再呼叫，材料不用重写。',
      '注意：失败点在钥匙，不在你写的经过。修好 key，我们继续找缝。',
    ],
    profit: [
      '上游拒单：API key 无效。修正密钥后重试，沉没成本仅此一次点击。',
      '鉴权失败 = 零产出。核对 DeepSeek key（完整、未吊销），再点本卡。',
      '链路通到网关被拦。优先修复凭据，再谈选项表；日记资产仍在。',
      '401/认证错误。配置项 api_key 有误，不是你的决策框架有问题。',
      '先把错误 key 换掉。通了再报价，否则分析仓位开不出来。',
    ],
    qiang: [
      '啧，钥匙不对，对面不让进。把上面 API key 好好核对一遍，别多空格少半截。',
      '不是哥不想说，是云端把错误 key 拦外面了。换成能用的再点我。',
      '鉴权失败懂不？就是密码错了。改对 DeepSeek 钥匙，日记还在，哥也还在。',
      '连不上别慌，多半 key 填飘了。修好再戳，哥接着给你唠实在的。',
      '哟，这串 key 不被认。检查复制粘贴，搞掂再叫强哥。',
    ],
    goutou: [
      '线路到了门口被拒：API key 无效。先修钥匙，关系策略可以稍后再拆。',
      '不是局面无解，是鉴权没过。核对顶部 DeepSeek key，改对再点军师。',
      '上游 401/认证失败。材料保留；你只需要换一把有效 key，再点这张卡。',
      '参谋没法隔空指挥模型。key 错了就换，换完我们继续谈下一步和边界。',
      '优先动作：修正 API key。其它招数等通道恢复后再给，避免空谈。',
    ],
  },
}

const KEY_ISSUE_FALLBACK = {
  empty: '请先在上方填入 API key（只存在本机），再点卡片。',
  bad: 'API key 无效或无权访问，请检查后重试。',
}

function pickKeyIssueLine(personaId, kind) {
  const pack = KEY_ISSUE_LINES[kind] && KEY_ISSUE_LINES[kind][personaId]
  if (!pack || !pack.length) {
    return KEY_ISSUE_FALLBACK[kind] || KEY_ISSUE_FALLBACK.bad
  }
  return pack[Math.floor(Math.random() * pack.length)]
}

function newConversation() {
  if (!canEdit.value) return
  stopGeneration()
  if (_newConversation()) resetConversationView()
}

function switchConversation(id) {
  if (!canEdit.value || id === currentId.value) return
  stopGeneration()
  if (_switchConversation(id)) resetConversationView()
}

function deleteConversation(id) {
  if (!canEdit.value) return
  if (activeReply.value?.conversationId === id) stopGeneration({ discard: true })
  if (_deleteConversation(id)) resetConversationView()
}

const PERSONA_COLORS = {
  gentle:    '#fbeaf2',   // 🐰 小暖
  rational:  '#fff1e6',   // 👩‍⚕️ Dr. Vito
  detective: '#eef7e9',   // 🕵️ 毛探长
  profit:    '#eaf4ff',   // 💰 Mercer
  qiang:     '#eeecff',   // 🧔 强哥
  goutou:    '#fff8e7',   // 🐶 狗头军师
}
function personaColor(p) {
  if (!p) return '#ffffff'
  return PERSONA_COLORS[p.id] || '#f0f0f0'   // 没配色的人格用浅灰兜底
}

// 静态立绘：默认 /personas/{id}/card.png + 像素渲染
// 高清图可用 flat 路径 /personas_files/{id}.jpg（避开个别系统目录锁死问题）
// photo=true → is-photo（image-rendering: auto），避免高清被 pixelated 撕碎
const PERSONA_PORTRAIT = {
  goutou:    { ext: 'jpg', photo: true, flat: true },
  detective: { ext: 'jpg', photo: true, flat: true },
  // gentle / rational / profit / qiang → 默认 png 像素图
}
function portraitExt(personaId) {
  const cfg = PERSONA_PORTRAIT[personaId]
  return (cfg && cfg.ext) || 'png'
}
function portraitUrl(personaId, kind = 'card') {
  const cfg = PERSONA_PORTRAIT[personaId]
  // 版本号：换图后可 +1 清缓存
  if (cfg && cfg.flat) {
    return `/personas_files/${personaId}.${cfg.ext || 'jpg'}?v=4`
  }
  return `/personas/${personaId}/${kind}.${portraitExt(personaId)}?v=4`
}
function portraitIsPhoto(personaId) {
  const cfg = PERSONA_PORTRAIT[personaId]
  if (cfg && typeof cfg.photo === 'boolean') return cfg.photo
  const ext = portraitExt(personaId)
  return ext === 'jpg' || ext === 'jpeg' || ext === 'webp'
}
function onPortraitError(e) {
  // 扩展名写错时自动试 png ↔ jpg，仍失败则隐藏，避免裂图
  const el = e && e.target
  if (!el) return
  const tried = el.dataset.altTried || ''
  const src = el.getAttribute('src') || ''
  if (!tried.includes('jpg') && /\.png(\?|$)/i.test(src)) {
    el.dataset.altTried = tried + 'jpg'
    el.src = src.replace(/\.png(\?|$)/i, '.jpg$1')
    el.classList.add('is-photo')
    return
  }
  if (!tried.includes('png') && /\.jpe?g(\?|$)/i.test(src)) {
    el.dataset.altTried = tried + 'png'
    el.src = src.replace(/\.jpe?g(\?|$)/i, '.png$1')
    el.classList.remove('is-photo')
    return
  }
  el.style.visibility = 'hidden'
}
function isTalking(personaId) {
  return loading.value && lastRequestedId.value === personaId
}

function saveKey() {
  keyStorageError.value = !lsSetRaw(LS.API_KEY, apiKey.value)
}

// 用户滚动时判断:离底部够近(80px 内)就继续自动跟随,否则别打扰他往上看
function onScroll() {
  const el = chatBox.value
  if (!el) return
  stick.value = el.scrollHeight - el.scrollTop - el.clientHeight < 80
}

async function scrollToBottom() {
  await nextTick()
  if (chatBox.value) chatBox.value.scrollTop = chatBox.value.scrollHeight
}

// 本会话里已经出现过的人格 id(+ 当前要点名的),给后端拼"在座名单"
function presentIdsFor(personaId) {
  const ids = new Set()
  for (const m of messages.value) {
    if (m.role === 'assistant' && m.persona?.id && isContextMessage(m)) ids.add(m.persona.id)
  }
  if (personaId) ids.add(personaId)
  return [...ids]
}

function buildTranscript() {
  return messages.value
    .filter(isContextMessage)
    .map(m => {
      const who = m.role === 'user' ? '用户' : (m.persona ? m.persona.name : 'AI')
      return `【${who}】${m.content}`
    })
    .join('\n')
}

/**
 * RAG 检索用 query：最后一条「真·assistant」之后的所有 user 原文，用换行拼接。
 * 本地提示、失败或取消的回复不会截断本段用户原文。
 * 无新用户话时返回空（后端跳过检索）。须在 push 空 assistant 之前调用。
 */
function userTextSinceLastAssistant() {
  const list = messages.value
  let lastAsst = -1
  for (let i = 0; i < list.length; i++) {
    if (list[i].role === 'assistant' && isContextMessage(list[i])) lastAsst = i
  }
  const parts = []
  for (let i = lastAsst + 1; i < list.length; i++) {
    if (list[i].role === 'user') {
      const t = (list[i].content || '').trim()
      if (t) parts.push(t)
    }
  }
  return parts.join('\n')
}

// 点卡前会作为 rag_query 的预览（随 messages 实时更新）
const pendingRagQuery = computed(() => userTextSinceLastAssistant())

function buildPersonaPayload(persona, continueCount) {
  const speakerName = persona ? persona.name : '你'
  let content =
    '下面是这场多人对话的完整记录,每行开头【】里是说话人(【用户】是真正的用户,其余是在场的 AI):\n\n' +
    buildTranscript() +
    `\n\n现在轮到你以【${speakerName}】的身份发言。只输出你自己要说的话,` +
    '不要加名字前缀,不要替"用户"或其他人说话、复述或续写他们的话。'
  if (continueCount > 1) {
    content +=
      `\n\n（补充指令）这是你在本轮用户倾诉之后的第 ${continueCount} 次发言。` +
      '请基于你上一次的回应继续深入，不要简单重复已说过的安慰或结论；' +
      '可以追问一个具体细节、推进一层分析，或给出更落地的下一步。只输出你自己的话。'
  }
  return [{ role: 'user', content }]
}

// 点名某人格：模型可选 search_knowledge；rag_query/rag_hits 仅作软提示与缓存
// Memory：总开关开时附带 active 事实，后端写入 system【关于用户的已知事实】
// skillId：null/缺省 → skill_ids=[] 不挂；有值 → skill_ids=[id]
async function streamOnePersona(reply, payload, ragQuery, skillId) {
  const personaId = reply.message.persona.id
  reply.debug = {
    ragQuery: ragQuery.trim(),
    memoryFacts: memoryFactsForChat().map(({ id, text }) => ({ id, text })),
  }
  const skill_ids = skillId ? [skillId] : []
  try {
    const res = await apiFetch('/api/chat', {
      method: 'POST',
      token: reply.scope.token,
      signal: reply.controller.signal,
      json: {
        messages: payload,
        api_key: apiKey.value,
        base_url: baseUrl,
        model: model.value,
        stream_protocol: 'sse-v1',
        persona_id: personaId,
        present_ids: presentIdsFor(personaId),
        rag_query: reply.debug.ragQuery,
        rag_hits: roundRagHits.value,
        memory_enabled: memoryEnabled.value,
        memory_facts: reply.debug.memoryFacts,
        // 用户显示名 → AI 称呼（头像仅 UI，不上传模型）
        user_display_name: displayName.value || '',
        // 点卡 []；浮层选方式 [skill_id] — 后端 skills_for_persona 白名单挂载
        skill_ids,
      },
    })
    if (!isCurrentReply(reply)) {
      await res.body?.cancel().catch(() => {})
      return
    }
    if (res.ok) parseRagDebugHeader(res, reply)
    await readChatReply(res, {
      signal: reply.controller.signal,
      onText(text) {
        if (!isCurrentReply(reply)) return
        reply.message.content += text
        if (stick.value) void scrollToBottom()
      },
    })
    if (!reply.message.content.trim()) throw new ReplyError('模型未返回内容，请重试。')
    finishReply(reply, 'complete')
  } catch (error) {
    if (!isCurrentReply(reply)) return
    const detail = error instanceof ReplyError ? error.message : '连接中断，请检查网络后重试。'
    if (error.keyRejected && !reply.message.content) {
      reply.message.content = pickKeyIssueLine(personaId, 'bad')
    }
    finishReply(reply, 'failed', detail)
  }
}

// 回车键的处理:Enter 发送用户日记,Ctrl+Enter 换行,输入法组字中的回车忽略
function onKeydown(e) {
  if (e.key !== 'Enter' || e.isComposing) return
  if (e.ctrlKey) {                 // Ctrl+Enter → 在光标处插入换行
    e.preventDefault()
    const ta = e.target
    const start = ta.selectionStart, end = ta.selectionEnd
    input.value = input.value.slice(0, start) + '\n' + input.value.slice(end)
    nextTick(() => { ta.selectionStart = ta.selectionEnd = start + 1 })
    return
  }
  if (e.shiftKey) return           // Shift+Enter → 交给默认(也是换行),不拦
  e.preventDefault()               // 单独的 Enter → 只记用户消息,不调 AI
  send()
}

// 只把用户话写进对话(像日记),不调用大模型;新用户输出后点卡次数从 0 再计
function send() {
  const text = input.value.trim()
  if (!text || loading.value || !canEdit.value) return

  appendMessage(scope.value, currentId.value, { role: 'user', content: text })
  input.value = ''
  // 设计：有新的用户消息才重置（本段重新开始）
  resetSpeakCounts()
  // 用户有新倾诉 → 本轮旧 hits 作废，等下次点卡重新检索
  clearRoundRagCache()
  stick.value = true
  void scrollToBottom()
}

/**
 * 尚无用户倾诉:本地开场(零 token)。有用户消息后:点谁谁说;同人第 2+ 次加继续深入。
 * @param {{ skillId?: string|null }} [opts]
 *   skillId: null/缺省=不挂 skill；有值=本轮挂该方式（POST skill_ids）
 */
async function requestPersona(personaId, opts = {}) {
  // 防止重复点同一人格时,上一次还没返回就又发起请求
  if (loading.value || !canGenerate.value) return
  const persona = personas.value.find(p => p.id === personaId)
  if (!persona) return

  lastRequestedId.value = personaId
  closePersonaPanel()

  // 本轮 skill：优先 opts；否则看 lastSkillMenuChoice（浮层点选会先写入）
  const skillId =
    opts.skillId !== undefined
      ? opts.skillId
      : (lastSkillMenuChoice.value &&
        lastSkillMenuChoice.value.personaId === personaId
        ? lastSkillMenuChoice.value.skillId
        : null)

  // —— 用户还没写过字:绝不调 DeepSeek,随机本地开场(可反复点换一条) ——
  // localOnly：只展示，不进 buildTranscript / 不进模型前文，也不计入深入角标
  const hasUserMessage = messages.value.some(m => m.role === 'user')
  if (!hasUserMessage) {
    const content = pickLocalOpener(personaId)
    appendMessage(scope.value, currentId.value, { role: 'assistant', content, persona, localOnly: true })
    syncSpeakCountsFromMessages()
    stick.value = true
    await scrollToBottom()
    return
  }

  // 空 key：不弹窗、不调模型，人设随机一句（localOnly 不计入深入角标）
  if (!String(apiKey.value || '').trim()) {
    appendMessage(scope.value, currentId.value, {
      role: 'assistant',
      content: pickKeyIssueLine(personaId, 'empty'),
      persona,
      localOnly: true,
    })
    syncSpeakCountsFromMessages()
    stick.value = true
    await scrollToBottom()
    return
  }
  if (!model.value) { alert('请填写模型名'); return }

  // 本段（最后一条 user 之后）已请该人格次数 + 1 → 继续深入指令
  const n = (speakCountSinceUser.value[personaId] || 0) + 1

  // rag_query 须在 push 空 assistant 之前推导
  const ragQuery = userTextSinceLastAssistant()
  const payload = buildPersonaPayload(persona, n)
  const reply = startReply(persona)
  if (!reply) return
  maybeAutoProposeOnCardClick(ragQuery)
  stick.value = true
  void scrollToBottom()
  await streamOnePersona(reply, payload, ragQuery, skillId)
}

function onPageHide() {
  stopGeneration()
}

onBeforeUnmount(() => {
  window.removeEventListener('online', retrySync)
  window.removeEventListener('pagehide', onPageHide)
  stopGeneration()
  cancelProposal()
})

onMounted(async () => {
  window.addEventListener('online', retrySync)
  window.addEventListener('pagehide', onPageHide)
  if (token.value) void restoreIdentity()
  else selectIdentity(null)
  try {
    personas.value = await apiGetJson('/api/personas')
  } catch (e) {
    console.error('拉取人格列表失败,后端开了吗?', e)
  }
})
</script>

<template>
  <div class="app" @click="closePersonaPanel">
    <!-- 最左:导航栏(logo + 模式 + 头像) -->
    <nav class="rail">
      <div class="rail-logo-wrap" title="Real Talking">
        <img class="rail-logo" src="/logo.png" alt="Real Talking" draggable="false" />
      </div>
      <button class="rail-btn active" type="button" title="多人格圆桌(当前模式)">💬</button>
      <button class="rail-btn" type="button" disabled title="情景描述 · 即将上线">🎭</button>
      <button class="rail-btn" type="button" disabled title="长线深聊 · 即将上线">🌱</button>
      <span class="rail-spacer"></span>
      <!-- 「我」：记忆 / 调试 / 登录登出入口 -->
      <div class="me-wrap">
        <button
          type="button"
          class="rail-avatar me-btn"
          :class="{ on: meMenuOpen, pulse: memoryEnabled && pendingMemoryCount > 0 }"
          :title="displayName + (isLoggedIn ? ' · 已登录' : ' · 菜单')"
          @click.stop="toggleMeMenu"
        >
          <img class="me-avatar-img" :src="avatarSrc" :alt="displayName" draggable="false" />
          <span v-if="memoryEnabled && pendingMemoryCount" class="me-badge">
            {{ pendingMemoryCount > 9 ? '9+' : pendingMemoryCount }}
          </span>
        </button>
        <div v-if="meMenuOpen" class="me-menu" @click.stop>
          <div class="me-menu-head">
            <img class="me-menu-avatar" :src="avatarSrc" alt="" draggable="false" />
            <div class="me-menu-head-text">
              <div class="me-menu-name">{{ displayName }}</div>
              <div class="me-menu-sub">
                <template v-if="isLoggedIn">@{{ user.username }}</template>
                <template v-else>游客</template>
              </div>
            </div>
          </div>
          <button type="button" class="me-menu-item" @click="openProfileFromMe">个人中心</button>
          <button type="button" class="me-menu-item" @click="openMemoryFromMe">
            记忆
            <span v-if="pendingMemoryCount" class="me-menu-tag">{{ pendingMemoryCount }} 待确认</span>
          </button>
          <button type="button" class="me-menu-item" @click="openDebugFromMe">调试</button>
          <div class="me-menu-sep"></div>
          <template v-if="isLoggedIn">
            <button v-if="guestHasData" type="button" class="me-menu-item" :disabled="!canImport"
                    @click="closeMeMenu(); importPromptOpen = true">导入游客数据</button>
            <button type="button" class="me-menu-item" :disabled="!canRecoverDraft"
                    @click="openDraftPicker">恢复本机草稿</button>
            <button type="button" class="me-menu-item danger" @click="logoutFromMe">登出</button>
          </template>
          <template v-else-if="scope">
            <button type="button" class="me-menu-item" @click="openAuthFromMe('login')">登录</button>
            <button type="button" class="me-menu-item primary" @click="openAuthFromMe('register')">注册</button>
          </template>
        </div>
      </div>
    </nav>
    <!-- 点空白处收起「我」菜单 -->
    <div v-if="meMenuOpen" class="me-backdrop" @click="closeMeMenu"></div>

    <!-- 中间:最近对话 -->
    <aside class="sidebar">
      <button class="new-btn" type="button" :disabled="!canEdit" @click="newConversation">
        新对话 <span class="plus" aria-hidden="true">＋</span>
      </button>
      <div class="conv-list">
        <div v-for="c in sortedConversations" :key="c.id"
             :class="['conv-item', { active: c.id === currentId }]"
             @click="switchConversation(c.id)">
          <span class="conv-title">{{ c.title || '新对话' }}</span>
          <button class="conv-del" type="button" title="删除这段对话" :disabled="!canEdit"
                  @click.stop="deleteConversation(c.id)">×</button>
        </div>
        <p v-if="sortedConversations.length === 0" class="conv-empty">还没有对话</p>
      </div>
    </aside>

    <!-- 右:主聊天面板 -->
    <main class="main">
      <header class="topbar">
        <div class="brand" title="Real Talking">
          <img class="brand-logo" src="/logo.png" alt="Real Talking" draggable="false" />
        </div>
        <div class="settings">
          <input v-model="apiKey" @blur="saveKey" type="password"
                 placeholder="你的 DeepSeek API key(只存在本机)" />
          <select v-model="modelSelect" class="model">
            <option value="deepseek-v4-flash">deepseek-v4-flash · 默认</option>
            <option value="deepseek-v4-pro">deepseek-v4-pro</option>
            <option value="__custom__">自定义…</option>
          </select>
          <input v-if="modelSelect === '__custom__'" v-model="customModel" class="custom-model"
                 placeholder="模型名,如 deepseek-v4-flash" />
        </div>
      </header>

      <div v-if="cloudStatus || localStatus || authStorageError || keyStorageError || importNotice" class="save-status">
        <span role="status">
          <span v-if="localStatus === 'saved'">本机已保存</span>
          <span v-if="localStatus === 'failed'">浏览器保存失败。当前改动可能在刷新后丢失。</span>
          <span v-if="cloudStatus">{{ cloudStatus }}</span>
          <span v-if="importNotice">{{ importNotice }}</span>
          <span v-if="authStorageError">{{ authStorageError }}</span>
          <span v-if="keyStorageError">浏览器无法保存 API key。</span>
        </span>
        <button v-if="restoreState === 'failed' || (phase === 'loadFailed' && !needsReview) ||
                      issue?.kind === 'retry' || localStatus === 'failed'"
                type="button" @click="retrySync">重试</button>
        <button v-if="needsReview" type="button" @click="openSyncReview">核对本机与云端</button>
        <button v-if="issue?.kind === 'reload'" type="button" @click="reloadForSync">刷新页面</button>
        <button v-if="issue?.kind === 'reauth'" type="button" @click="onLogout">登出并重新登录</button>
        <button v-if="restoreState === 'failed'" type="button" @click="onLogout">继续以游客身份使用</button>
        <button v-if="authStorageError" type="button" @click="saveToken">重试保存登录状态</button>
        <button v-if="keyStorageError" type="button" @click="saveKey">重试保存 API key</button>
      </div>
      <p v-if="legacyShared" class="legacy-status">旧版本的共用缓存已原样保留，待确认归属后再恢复。</p>

      <div class="persona-bar">
        <div class="personas">
          <div
            v-for="p in personas"
            :key="p.id"
            class="persona-slot"
            :class="{ 'panel-open': panelOpenId === p.id }"
            @mouseenter="onPersonaSlotEnter(p.id)"
            @mouseleave="onPersonaSlotLeave(p.id)"
          >
            <button type="button"
                    :class="['persona-card', {
                      active: lastRequestedId === p.id,
                      talking: isTalking(p.id),
                      'panel-open': panelOpenId === p.id,
                    }]"
                    :style="{ '--tint': personaColor(p) }"
                    :disabled="loading || !canGenerate"
                    :title="!messages.some(m => m.role === 'user')
                      ? `点 ${p.name}：本地开场，不调用模型`
                      : (skillCount(p.id)
                        ? `点卡片：随便聊；悬停/点按可看可选${personaPanel(p.id).skillWord}`
                        : (speakCountSinceUser[p.id]
                          ? `本轮已请 ${speakCountSinceUser[p.id]} 次，再点将请 ${p.name} 继续深入`
                          : `点 ${p.name} 请他根据当前记录回复`))"
                    @click.stop="onPersonaCardClick(p.id)">
              <span v-if="speakCountSinceUser[p.id]" class="order">{{ speakCountSinceUser[p.id] }}</span>
              <span v-if="skillBadgeText(p.id)" class="skill-badge">{{ skillBadgeText(p.id) }}</span>
              <div class="card-portrait">
                <img class="persona-art" :class="{ 'is-photo': portraitIsPhoto(p.id) }"
                     :src="portraitUrl(p.id, 'card')" :alt="p.name"
                     width="64" height="64" draggable="false"
                     @error="onPortraitError" />
              </div>
              <div class="card-meta">
                <div class="p-name">{{ p.name }}</div>
                <div class="p-tags">
                  <span v-for="(tag, ti) in personaMeta(p.id).tags" :key="ti" class="p-tag">· {{ tag }}</span>
                </div>
              </div>
            </button>

            <!-- 悬停/点按浮层：intro + 人格引导 + 可选方式（0 缝贴卡底，离开延迟收起） -->
            <div
              v-show="panelOpenId === p.id"
              class="card-panel"
              role="dialog"
              :aria-label="`${p.name} 简介与可选方式`"
              @click.stop
            >
              <p class="p-intro">{{ personaIntro(p.id) }}</p>
              <p class="p-guide">{{ personaPanel(p.id).guide }}</p>
              <template v-if="skillCount(p.id)">
                <div class="p-panel-divider" aria-hidden="true"></div>
                <div class="p-skill-list">
                  <button
                    v-for="s in personaPanel(p.id).skills"
                    :key="s.id"
                    type="button"
                    class="p-skill-opt"
                    :disabled="loading || !canGenerate || !messages.some(m => m.role === 'user')"
                    @click="pickSkillFromPanel(p.id, s.id)"
                  >
                    {{ s.blurb }}
                  </button>
                </div>
              </template>
            </div>
          </div>
        </div>
        <p class="hint" title="先写日记再点卡；有绝活的卡可悬停看可选方式；空聊点卡本地开场；左下角「我」">
          先写日记再点卡请人听 · 悬停卡片可看可选方式/绝活 · 点卡片本身先随便聊 · 空聊点卡本地开场
        </p>
      </div>

      <div class="chat" ref="chatBox" @scroll="onScroll">
        <div v-if="visibleMessages.length === 0" class="hero">
          <div class="hero-frame" aria-hidden="true">
            <img class="hero-art" src="/personas/gentle/card.png" alt="" width="80" height="80" draggable="false" />
          </div>
          <h2 class="hero-title">我想我们会一直在</h2>
          <p class="hero-sub">先写下来，再点一位朋友。<br />空着点卡片，他们会先自我介绍并请你开口。</p>
        </div>
        <div v-for="(m, i) in visibleMessages" :key="m.id || i" :class="['row', m.role]">
          <div class="bubble"
               :style="m.role === 'assistant' && m.persona ? { background: personaColor(m.persona) } : null">
            <div v-if="m.role === 'assistant' && m.persona" class="who">
              <img class="who-art" :class="{ 'is-photo': portraitIsPhoto(m.persona.id) }"
                   :src="portraitUrl(m.persona.id, 'card')"
                   :alt="m.persona.name" width="40" height="40" draggable="false"
                   @error="onPortraitError" />
              <span class="who-name">{{ m.persona.name }}</span>
            </div>
            <div v-else-if="m.role === 'user'" class="who user-who">
              <img class="who-art" :src="avatarSrc" :alt="displayName" width="40" height="40" draggable="false" />
              <span class="who-name">{{ displayName }}</span>
            </div>
            <div v-if="m.content || m.responseState === 'streaming'">{{ m.content || '…' }}</div>
            <div v-if="m.responseState === 'cancelled'" class="reply-status">已停止生成</div>
            <div v-else-if="m.responseState === 'failed'" class="reply-status">生成失败 · {{ m.responseError }}</div>
          </div>
        </div>
      </div>

      <form class="composer" @submit.prevent="send">
        <textarea v-model="input" rows="2" :disabled="loading || !canEdit"
                  placeholder="写点真心话(可多段)… Enter 记入日记 · 再点卡片要回复 · Ctrl+Enter 换行"
                  @keydown="onKeydown"></textarea>
        <button v-if="loading" class="send-btn stop-btn" type="button" @click="stopGeneration()">停止生成</button>
        <button v-else class="send-btn" :disabled="!canEdit" title="发送">↑</button>
      </form>
    </main>

    <!-- M1：有待确认且窗未开时，强提示（贴近左侧「我」） -->
    <button
      v-if="memoryEnabled && pendingMemoryCount > 0 && !memFloatOpen"
      type="button"
      class="mem-pending-toast"
      @click="openPendingPanel"
    >
      有 <b>{{ pendingMemoryCount }}</b> 条记忆待确认 — 点此处理
    </button>

    <!-- 点空白收起记忆/调试浮窗 -->
    <div
      v-if="memFloatOpen || ragFloatOpen"
      class="float-backdrop"
      @click="closeFloatPanels"
    ></div>

    <!-- Memory 悬浮窗（从「我」打开；开关在面板内） -->
    <div
      v-if="memFloatOpen"
      class="float-win mem-float"
      role="dialog"
      aria-label="记忆"
      @click.stop
    >
      <header class="float-win-head">
        <strong>记忆</strong>
        <span class="float-win-sub">
          <template v-if="memoryEnabled">
            {{ activeMemoryItems.length }} 在用
            <template v-if="pendingMemoryCount"> · {{ pendingMemoryCount }} 待确认</template>
          </template>
          <template v-else>已关闭</template>
        </span>
        <button type="button" class="float-win-close" @click="memFloatOpen = false" title="关闭">×</button>
      </header>

      <div class="float-win-body">
        <!-- 总开关放在记忆面板内 -->
        <label class="mem-switch-row" title="关闭后不写入、不注入；本机/云端已有数据保留">
          <input type="checkbox" v-model="memoryEnabled" :disabled="!canEditMemory" @change="saveMemoryEnabled" />
          <span>启用跨会话记忆</span>
        </label>
        <p v-if="!canEditMemory" class="mem-tip">拉取云端记忆后即可编辑。</p>
        <p v-else-if="!memoryEnabled" class="mem-tip">
          开关关闭时：不自动抽申请、不向人格注入记忆。已保存的条目仍保留，可再打开。
        </p>
        <template v-else>
          <p class="mem-tip">
            <b>点卡</b>：有新用户话时自动抽申请（并行、本段一次）；
            也可手填或「再抽本段」。
            <b>确认后</b>才进「我的记忆」并在下次点卡注入。
          </p>

          <!-- M1：待确认强提示 + 批量操作 -->
          <div v-if="pendingMemoryCount > 0" class="mem-pending-banner">
            <div class="mem-pending-banner-text">
              待确认 <b>{{ pendingMemoryCount }}</b> 条
              <span v-if="lastProposeDebug && lastProposeDebug.auto"> · 来自点卡自动抽取</span>
            </div>
            <div class="mem-add-row">
              <button type="button" class="mem-btn primary" @click="confirmAllPending">全部确认</button>
              <button type="button" class="mem-btn" @click="rejectAllPending">全部忽略</button>
              <button type="button" class="mem-btn ghost" @click="memoryTab = 'pending'">只看申请单</button>
            </div>
          </div>

          <!-- M2：本轮点卡注入了哪些 active 记忆 -->
          <div v-if="lastMemoryInject" class="mem-inject-block">
            <div class="mem-section-label">本轮注入（点卡后更新）</div>
            <p class="mem-tip">
              mode=<b>{{ lastMemoryInject.mode }}</b>
              · 池 {{ lastMemoryInject.pool_size }} 条
              · 注入 {{ (lastMemoryInject.selected || []).length }} 条
              <template v-if="lastMemoryInject.related != null"> · 相关 {{ lastMemoryInject.related }}</template>
              <template v-if="lastMemoryInject.diversity != null"> · 抽样 {{ lastMemoryInject.diversity }}</template>
            </p>
            <ul v-if="lastMemoryInject.selected && lastMemoryInject.selected.length" class="mem-list">
              <li v-for="(s, i) in lastMemoryInject.selected" :key="i" class="mem-item">
                <span class="mem-pick-tag" :class="'pick-' + (s.pick || 'all')">{{ pickLabel(s.pick) }}</span>
                <span class="mem-text">{{ s.text ?? '本次请求快照中没有这条记忆的文案' }}</span>
                <span v-if="s.score != null" class="mem-score">{{ s.score }}</span>
              </li>
            </ul>
            <p v-else class="mem-empty">本轮未注入记忆（开关关 / 无 active / 选取为空）</p>
          </div>

          <!-- 自动抽取摘要 + 手动再抽 -->
          <div class="mem-propose-block">
            <div class="mem-section-label">本段抽取</div>
            <button type="button" class="mem-btn primary mem-btn-block"
                    :disabled="memoryProposing || !pendingRagQuery"
                    :title="pendingRagQuery
                      ? '强制再抽本段（点卡已自动抽过时可手点）'
                      : '本段无用户新话，先 Enter 写日记'"
                    @click="proposeMemoriesFromSegment">
              {{ memoryProposing ? '抽取中…' : '再抽本段申请' }}
            </button>
            <pre v-if="pendingRagQuery" class="mem-segment-pre" title="将作为 user_text 送给 propose">{{ pendingRagQuery }}</pre>
            <p v-else class="mem-empty">本段用户话为空时不自动抽（与 rag_query 同源）。</p>
            <!-- M1：本段摘要（通过/丢弃） -->
            <div v-if="lastProposeDebug" class="mem-propose-debug">
              <p class="mem-tip">
                <b>摘要：</b>通过 {{ lastProposeDebug.proposed_n ?? 0 }} 条
                <template v-if="lastProposeDebug.dropped && lastProposeDebug.dropped.length">
                  · M4 丢弃 {{ lastProposeDebug.dropped.length }} 条
                </template>
                <br />{{ lastProposeDebug.reason }}
                <template v-if="lastProposeDebug.extract_note"> · {{ lastProposeDebug.extract_note }}</template>
              </p>
              <ul v-if="lastProposeDebug.dropped && lastProposeDebug.dropped.length" class="mem-dropped">
                <li v-for="(d, i) in lastProposeDebug.dropped" :key="i">
                  <span class="mem-drop-reason">{{ d.reason }}</span>
                  {{ d.fact_text || '（空）' }}
                </li>
              </ul>
            </div>
          </div>

          <!-- 手动写入：直接记入 / 进申请单 -->
          <div class="mem-add-block">
            <input v-model="memoryDraft" class="mem-input" maxlength="120"
                   placeholder="短事实，如：近期上夜班"
                   @keydown.enter.prevent="addMemoryPending" />
            <input v-model="memoryDraftQuote" class="mem-input mem-input-quote" maxlength="200"
                   placeholder="可选：对应原话摘录（申请单文案用）" />
            <div class="mem-add-row">
              <button type="button" class="mem-btn" :disabled="!memoryDraft.trim()"
                      @click="addMemoryPending" title="进入申请单，确认后才注入">
                加入申请单
              </button>
              <button type="button" class="mem-btn" :disabled="!memoryDraft.trim()"
                      @click="addMemoryActive" title="跳过申请单，立即 active">
                直接记入
              </button>
            </div>
          </div>

          <div class="mem-tabs">
            <button type="button" :class="['mem-tab', { on: memoryTab === 'active' }]"
                    @click="memoryTab = 'active'">我的记忆</button>
            <button type="button" :class="['mem-tab', { on: memoryTab === 'pending' }]"
                    @click="memoryTab = 'pending'">
              申请单
              <span v-if="pendingMemoryCount" class="mem-badge">{{ pendingMemoryCount }}</span>
            </button>
            <button type="button" :class="['mem-tab', { on: memoryTab === 'archived' }]"
                    @click="memoryTab = 'archived'">已归档</button>
            <button type="button" :class="['mem-tab', { on: memoryTab === 'rejected' }]"
                    @click="memoryTab = 'rejected'">
              已忽略
              <span v-if="rejectedMemoryCount" class="mem-badge soft">{{ rejectedMemoryCount }}</span>
            </button>
          </div>

          <!-- Tab：active -->
          <template v-if="memoryTab === 'active'">
            <ul v-if="activeMemoryItems.length" class="mem-list">
              <li v-for="item in activeMemoryItems" :key="item.id" class="mem-item">
                <template v-if="memoryEditingId === item.id">
                  <input v-model="memoryEditText" class="mem-input" maxlength="120"
                         @keydown.enter.prevent="saveEditMemory(item.id)"
                         @keydown.escape="cancelEditMemory" />
                  <button type="button" class="mem-btn" @click="saveEditMemory(item.id)">保存</button>
                  <button type="button" class="mem-btn ghost" @click="cancelEditMemory">取消</button>
                </template>
                <template v-else>
                  <span class="mem-text">{{ item.fact_text }}</span>
                  <button type="button" class="mem-btn ghost" @click="startEditMemory(item)">改</button>
                  <button type="button" class="mem-btn ghost" title="归档后不再注入"
                          @click="archiveMemory(item.id)">档</button>
                </template>
              </li>
            </ul>
            <p v-else class="mem-empty">暂无已确认记忆。可从申请单确认，或点「直接记入」。</p>
          </template>

          <!-- Tab：pending 申请单 -->
          <template v-else-if="memoryTab === 'pending'">
            <div v-if="pendingMemoryCount > 0" class="mem-add-row" style="margin-bottom:8px">
              <button type="button" class="mem-btn primary" @click="confirmAllPending">全部确认</button>
              <button type="button" class="mem-btn" @click="rejectAllPending">全部忽略</button>
            </div>
            <ul v-if="pendingMemoryItems.length" class="mem-list">
              <li v-for="item in pendingMemoryItems" :key="item.id" class="mem-item mem-item-pending">
                <div class="mem-pending-main">
                  <p class="mem-origin-tag" v-if="item.origin">
                    来源：{{ originLabel(item.origin) }}
                  </p>
                  <p class="mem-prompt">{{ item.prompt_to_user || '要记入这条吗？' }}</p>
                  <template v-if="memoryEditingId === item.id">
                    <input v-model="memoryEditText" class="mem-input" maxlength="120"
                           @keydown.enter.prevent="saveEditMemory(item.id)"
                           @keydown.escape="cancelEditMemory" />
                    <div class="mem-add-row">
                      <button type="button" class="mem-btn" @click="saveEditMemory(item.id)">保存文案</button>
                      <button type="button" class="mem-btn ghost" @click="cancelEditMemory">取消</button>
                    </div>
                  </template>
                  <template v-else>
                    <p class="mem-fact-line">
                      整理为：<b>{{ item.fact_text }}</b>
                      <span v-if="item.action_hint === 'update'" class="mem-hint-tag">更新旧条</span>
                      <span v-else-if="item.origin === 'propose'" class="mem-hint-tag soft">模型提案</span>
                    </p>
                    <div class="mem-add-row">
                      <button type="button" class="mem-btn primary" @click="confirmMemory(item.id)">
                        {{ item.action_hint === 'update' ? '确认更新' : '确认记入' }}
                      </button>
                      <button type="button" class="mem-btn ghost" @click="startEditMemory(item)">改文案</button>
                      <button type="button" class="mem-btn ghost" @click="rejectMemory(item.id)"
                              title="忽略后相似申请会被拦截；可在「已忽略」撤销">
                        忽略
                      </button>
                    </div>
                  </template>
                </div>
              </li>
            </ul>
            <p v-else class="mem-empty">申请单为空。用「加入申请单」试流程；P3 起模型提案也会出现在这里。</p>
          </template>

          <!-- Tab：archived -->
          <template v-else-if="memoryTab === 'archived'">
            <p class="mem-tip">已归档不注入、不拦申请；可恢复为在用，或彻底删除。</p>
            <ul v-if="archivedMemoryItems.length" class="mem-list archived">
              <li v-for="item in archivedMemoryItems" :key="item.id" class="mem-item">
                <span class="mem-text muted">{{ item.fact_text }}</span>
                <button type="button" class="mem-btn ghost" @click="restoreMemory(item.id)">恢复</button>
                <button type="button" class="mem-btn ghost danger" title="从列表彻底删除，不可恢复"
                        @click="deleteMemoryForever(item.id)">删除</button>
              </li>
            </ul>
            <p v-else class="mem-empty">没有已归档条目。</p>
          </template>

          <!-- Tab：rejected 已忽略（M4 会拦相似申请；可撤销） -->
          <template v-else-if="memoryTab === 'rejected'">
            <p class="mem-tip">
              忽略过的条目会参与去重，<b>相似内容不再自动进申请单</b>。
              误点可「撤销」回到申请单，或「删除」后不再拦截。
            </p>
            <ul v-if="rejectedMemoryItems.length" class="mem-list">
              <li v-for="item in rejectedMemoryItems" :key="item.id" class="mem-item">
                <span class="mem-text muted">{{ item.fact_text }}</span>
                <button type="button" class="mem-btn" title="回到申请单，可再确认记入"
                        @click="unrejectMemory(item.id)">撤销</button>
                <button type="button" class="mem-btn ghost danger" title="删除后不再拦截相似申请"
                        @click="deleteMemoryForever(item.id)">删除</button>
              </li>
            </ul>
            <p v-else class="mem-empty">没有已忽略条目。</p>
          </template>
        </template>
      </div>
    </div>

    <!-- 个人中心：显示名 + 预设头像 -->
    <div v-if="profileOpen" class="auth-mask" @click.self="closeProfile">
      <div class="auth-modal profile-modal" role="dialog" aria-label="个人中心">
        <header class="auth-modal-head">
          <strong>个人中心</strong>
          <button type="button" class="float-win-close" @click="closeProfile">×</button>
        </header>
        <p class="auth-tip">
          显示名给自己看，也会给 AI 当称呼。头像从预设里选（不做上传）。
          <template v-if="isLoggedIn">登录后保存到账号。</template>
          <template v-else>游客仅保存在本机。</template>
        </p>
        <div class="profile-preview">
          <img class="profile-preview-img" :src="draftAvatarSrc" alt="" draggable="false" />
          <div class="profile-preview-meta">
            <div class="profile-preview-name">{{ (draftName || '').trim() || '我' }}</div>
            <div class="profile-preview-sub" v-if="isLoggedIn">登录名 @{{ user.username }}</div>
          </div>
        </div>
        <label class="auth-field">显示名
          <input v-model="draftName" maxlength="24" placeholder="例如：小明"
                 @keydown.enter.prevent="saveProfile" />
        </label>
        <div class="profile-avatar-label">选择头像</div>
        <div class="profile-avatar-grid">
          <button
            v-for="a in catalog"
            :key="a.id"
            type="button"
            class="profile-avatar-cell"
            :class="{ on: draftAvatarId === a.id }"
            :title="a.name"
            @click="draftAvatarId = a.id"
          >
            <img :src="avatarUrl(a.id)" :alt="a.name" draggable="false" />
          </button>
        </div>
        <p v-if="profileError" class="auth-error">{{ profileError }}</p>
        <div class="auth-actions">
          <button type="button" class="auth-btn primary" :disabled="profileBusy" @click="saveProfile">
            {{ profileBusy ? '…' : '保存' }}
          </button>
          <button type="button" class="auth-btn ghost" :disabled="profileBusy" @click="closeProfile">取消</button>
        </div>
      </div>
    </div>

    <!-- 登录 / 注册 -->
    <div v-if="authOpen" class="auth-mask" @click.self="closeAuth">
      <div class="auth-modal" role="dialog" aria-label="账号">
        <header class="auth-modal-head">
          <strong>{{ authMode === 'register' ? '注册' : '登录' }}</strong>
          <button type="button" class="float-win-close" @click="closeAuth">×</button>
        </header>
        <p class="auth-tip">
          游客可不登录使用（数据在本机）。登录后对话与记忆同步到服务器，API key 仍只存在本机。
        </p>
        <label class="auth-field">用户名
          <input v-model="authUsername" autocomplete="username" maxlength="32"
                 placeholder="3–32 位字母数字下划线" @keydown.enter.prevent="onSubmitAuth" />
        </label>
        <label class="auth-field">密码
          <input v-model="authPassword" type="password" autocomplete="current-password"
                 placeholder="至少 6 位" @keydown.enter.prevent="onSubmitAuth" />
        </label>
        <p v-if="authError" class="auth-error">{{ authError }}</p>
        <div class="auth-actions">
          <button type="button" class="auth-btn primary" :disabled="authBusy" @click="onSubmitAuth">
            {{ authBusy ? '…' : (authMode === 'register' ? '注册并登录' : '登录') }}
          </button>
          <button type="button" class="auth-btn ghost" :disabled="authBusy"
                  @click="authMode = authMode === 'register' ? 'login' : 'register'">
            {{ authMode === 'register' ? '已有账号？去登录' : '没有账号？去注册' }}
          </button>
        </div>
      </div>
    </div>

    <!-- 导入本机游客数据 -->
    <div v-if="importPromptOpen" class="auth-mask">
      <div class="auth-modal" role="dialog" aria-label="导入本机数据">
        <header class="auth-modal-head">
          <strong>导入本机数据？</strong>
          <button type="button" class="float-win-close" :disabled="importBusy" @click="importPromptOpen = false">×</button>
        </header>
        <p class="auth-tip">
          检测到本机有游客对话或记忆。可合并到当前账号，或用本机数据覆盖云端，也可跳过。
        </p>
        <div class="auth-actions col">
          <button type="button" class="auth-btn primary" :disabled="importBusy" @click="onImportLocal('merge')">合并导入</button>
          <button type="button" class="auth-btn" :disabled="importBusy" @click="onImportLocal('replace')">覆盖云端</button>
          <button type="button" class="auth-btn ghost" :disabled="importBusy" @click="importPromptOpen = false">跳过</button>
        </div>
      </div>
    </div>

    <WorkspaceReview v-if="reviewOpen && needsReview"
                     :local="workspaceData" :cloud="reviewCloud" :issue="issue"
                     :busy="reviewBusy || syncing" :error="reviewError" :can-resubmit="canResubmit"
                     @close="reviewOpen = false" @refresh="openSyncReview" @resolve="resolveSyncReview" />

    <div v-if="draftPickerOpen" class="auth-mask" @click.self="draftPickerOpen = false">
      <div class="auth-modal" role="dialog" aria-label="恢复本机草稿">
        <header class="auth-modal-head">
          <strong>恢复本机草稿</strong>
          <button type="button" class="float-win-close" aria-label="关闭草稿列表" @click="draftPickerOpen = false">×</button>
        </header>
        <p v-if="!draftOptions.length" class="auth-tip">当前账号没有其他页面留下的待同步草稿。</p>
        <div v-else class="auth-actions col">
          <button v-for="draft in draftOptions" :key="draft.id" type="button" class="auth-btn"
                  @click="restoreLocalDraft(draft.id)">
            恢复 {{ draft.count }} 项改动
            <template v-if="draft.savedAt">· {{ new Date(draft.savedAt).toLocaleString('zh-CN') }}</template>
          </button>
        </div>
      </div>
    </div>

    <!-- 调试悬浮窗：RAG tool + Memory 注入 -->
    <div
      v-if="ragFloatOpen"
      class="float-win rag-float"
      role="dialog"
      aria-label="调试"
      @click.stop
    >
      <header class="float-win-head">
        <strong>调试</strong>
        <span class="float-win-sub">RAG Tool · Memory 注入</span>
        <button type="button" class="float-win-close" @click="ragFloatOpen = false" title="关闭">×</button>
      </header>
      <div class="float-win-body rag-debug-body">
        <!-- M2 也在调试窗放一份，方便对照 -->
        <div class="rag-debug-block" v-if="lastMemoryInject">
          <div class="rag-debug-label">Memory 本轮注入 · mode={{ lastMemoryInject.mode }}</div>
          <ul v-if="lastMemoryInject.selected && lastMemoryInject.selected.length" class="mem-list">
            <li v-for="(s, i) in lastMemoryInject.selected" :key="'mi'+i" class="mem-item">
              <span class="mem-pick-tag" :class="'pick-' + (s.pick || 'all')">{{ pickLabel(s.pick) }}</span>
              <span class="mem-text">{{ s.text ?? '本次请求快照中没有这条记忆的文案' }}</span>
            </li>
          </ul>
          <p v-else class="rag-debug-empty">未注入</p>
        </div>
        <div class="rag-debug-block">
          <div class="rag-debug-label">① 待检索 rag_query（上次 AI 之后的用户话）</div>
          <pre class="rag-debug-pre">{{ pendingRagQuery || '（空 → 无新用户话时模型多靠剧本/缓存）' }}</pre>
        </div>
        <div class="rag-debug-block" v-if="lastRagDebug">
          <div class="rag-debug-label">
            ② 上次点卡结果
            <span :class="['rag-badge', lastRagDebug.injected ? 'ok' : 'skip']">
              {{ lastRagDebug.injected ? '有 hits/注入痕迹' : '未注入知识' }}
            </span>
          </div>
          <p class="rag-debug-meta">
            {{ lastRagDebug.reason }}
            <template v-if="lastRagDebug.mode"> · mode={{ lastRagDebug.mode }}</template>
            · TOP_K={{ lastRagDebug.top_k }}
            · 阈值={{ lastRagDebug.threshold }}
            <template v-if="lastRagDebug.persona_id"> · 人格={{ lastRagDebug.persona_id }}</template>
          </p>
          <pre v-if="lastRagDebug.query" class="rag-debug-pre">模型检索词：{{ lastRagDebug.query }}</pre>
          <p v-else-if="lastRagDebug.mode === 'tool_call'" class="rag-debug-meta">服务端未返回模型检索词。</p>
          <pre v-if="lastRagDebug.sentQuery" class="rag-debug-pre">本次发送的用户新话：{{ lastRagDebug.sentQuery }}</pre>
          <p v-if="roundRagHits.length && !pendingRagQuery" class="rag-debug-meta">
            本轮缓存 hits：{{ roundRagHits.length }} 条
            <template v-if="roundRagQuery">
              （{{ roundRagQuery.slice(0, 40) }}{{ roundRagQuery.length > 40 ? '…' : '' }}）
            </template>
          </p>
          <ul v-if="lastRagDebug.hits && lastRagDebug.hits.length" class="rag-hits">
            <li v-for="(h, i) in lastRagDebug.hits" :key="i">
              <span :class="['rag-score', scoreClass(h.score)]">{{ h.score }}</span>
              <span class="rag-hit-text">{{ h.text }}</span>
            </li>
          </ul>
          <p v-else class="rag-debug-empty">无命中片段</p>
        </div>
        <p v-else class="rag-debug-empty">点一次人格卡片后，这里显示检索/Tool 详情</p>
        <p class="rag-debug-tip">
          mode=tool_call：模型调了 search；mode=no_tool：直接回。
          与「记忆」无关——记忆是用户确认的跨会话事实。
        </p>
      </div>
    </div>
  </div>
</template>

<!-- 全局重置 -->
<style>
html, body, #app { margin: 0; height: 100%; }
body { background: #c8b89a; }
</style>

<style scoped>
.app, .app * { box-sizing: border-box; }
.app {
  /* 星露谷式木纹 / 羊皮纸 tokens */
  --bg: #c8b89a;
  --bg-deep: #a89070;
  --panel: #f4e8c8;
  --panel-2: #efe0b8;
  --ink: #3a2e22;
  --muted: #7a6a55;
  --line: #5c4a32;
  --line-soft: #b8a078;
  --accent: #3d7a4a;
  --accent-soft: #d4e8c8;
  --wood: #6b5344;
  --wood-dark: #4a3a2e;
  --radius: 6px;
  --radius-sm: 4px;
  --shadow: 4px 4px 0 rgba(58, 46, 34, 0.18);

  display: flex;
  gap: 10px;
  height: 100vh;
  padding: 10px;
  background:
    radial-gradient(ellipse at 20% 0%, rgba(255,255,255,.12), transparent 50%),
    linear-gradient(180deg, #d4c4a0 0%, var(--bg) 40%, var(--bg-deep) 100%);
  color: var(--ink);
  font-family: "Segoe UI", "PingFang SC", "Microsoft YaHei", system-ui, sans-serif;
  font-size: 14.5px;
}

/* ---- 左栏(加宽以容纳横版 logo) ---- */
.rail {
  flex: 0 0 118px; background: var(--wood); border: 3px solid var(--wood-dark);
  border-radius: var(--radius); box-shadow: var(--shadow);
  display: flex; flex-direction: column; align-items: center; gap: 10px;
  padding: 12px 8px 14px;
}
.rail-logo-wrap {
  width: 100%;
  padding: 6px 4px 8px;
  border-bottom: 2px solid rgba(42, 32, 24, 0.35);
  margin-bottom: 2px;
}
.rail-logo {
  width: 100%;
  height: auto;
  min-height: 44px;
  max-height: 72px;
  object-fit: contain;
  object-position: center;
  display: block;
  image-rendering: pixelated;
  image-rendering: crisp-edges;
  border-radius: 4px;
}
.rail-btn {
  width: 100%; max-width: 92px; height: 42px; border: 2px solid transparent; border-radius: 4px;
  background: transparent; cursor: pointer; font-size: 18px;
  display: flex; align-items: center; justify-content: center;
}
.rail-btn:hover:not(:disabled) { background: rgba(255,255,255,.12); }
.rail-btn.active { background: var(--panel); border-color: #2a2018; }
.rail-btn:disabled { opacity: .35; cursor: not-allowed; }
.rail-spacer { flex: 1; }
.rail-avatar {
  width: 40px; height: 40px; border-radius: 4px; border: 2px solid #2a2018;
  background: var(--panel-2); color: var(--muted);
  display: flex; align-items: center; justify-content: center; font-size: 12px; font-weight: 700;
}
.me-wrap { position: relative; width: 100%; display: flex; justify-content: center; }
.me-btn {
  position: relative;
  border: 2px solid #2a2018;
  cursor: pointer;
  font: inherit;
  padding: 0;
  overflow: hidden;
  width: 44px; height: 44px;
  border-radius: 6px;
  background: var(--panel-2);
}
.me-btn.on {
  border-color: #1a120c;
  box-shadow: 0 0 0 2px rgba(255,255,255,.35);
}
.me-btn.pulse {
  animation: mem-pulse 1.6s ease-in-out infinite;
}
.me-avatar-img {
  width: 100%; height: 100%;
  object-fit: cover;
  image-rendering: pixelated;
  image-rendering: crisp-edges;
  display: block;
}
.me-badge {
  position: absolute;
  top: -6px; right: -6px;
  min-width: 16px; height: 16px; padding: 0 3px;
  border-radius: 8px;
  background: #c44; color: #fff;
  font-size: 9px; font-weight: 800;
  display: flex; align-items: center; justify-content: center;
  border: 2px solid var(--wood);
  z-index: 1;
}
.me-backdrop {
  position: fixed; inset: 0; z-index: 35;
  background: transparent;
}
.me-menu {
  position: absolute;
  left: calc(100% + 10px);
  bottom: 0;
  z-index: 36;
  min-width: 188px;
  padding: 6px;
  background: var(--panel);
  border: 3px solid var(--line);
  border-radius: var(--radius);
  box-shadow: var(--shadow);
}
.me-menu-head {
  display: flex; align-items: center; gap: 8px;
  padding: 6px 8px 10px;
  border-bottom: 1px dashed var(--line-soft);
  margin-bottom: 4px;
}
.me-menu-avatar {
  width: 36px; height: 36px; border-radius: 4px;
  border: 2px solid var(--line-soft);
  object-fit: cover;
  image-rendering: pixelated;
  image-rendering: crisp-edges;
}
.me-menu-head-text { min-width: 0; flex: 1; }
.me-menu-name {
  font-size: 13px; font-weight: 800; color: var(--ink);
  overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
}
.me-menu-sub {
  font-size: 11px; font-weight: 600; color: var(--muted);
}
.me-menu-item {
  display: flex; align-items: center; justify-content: space-between; gap: 8px;
  width: 100%;
  padding: 8px 10px;
  border: 2px solid transparent;
  border-radius: var(--radius-sm);
  background: transparent;
  font: inherit; font-size: 13px; font-weight: 700;
  color: var(--ink); cursor: pointer; text-align: left;
}
.me-menu-item:hover { background: var(--panel-2); border-color: var(--line-soft); }
.me-menu-item.primary { color: var(--accent); }
.me-menu-item.danger { color: #a04040; }
.me-menu-tag {
  font-size: 10px; font-weight: 800;
  padding: 1px 6px; border-radius: 8px;
  background: #f0c8c8; color: #6a2020;
}
.me-menu-sep {
  height: 1px; margin: 4px 6px;
  background: var(--line-soft);
}

/* ---- 侧栏对话列表 ---- */
.sidebar {
  flex: 0 0 148px; background: var(--panel); border: 3px solid var(--line);
  border-radius: var(--radius); box-shadow: var(--shadow);
  padding: 10px 8px; display: flex; flex-direction: column; gap: 8px; min-height: 0;
}
.new-btn {
  display: flex; align-items: center; justify-content: space-between; padding: 10px 12px;
  border: 3px solid var(--wood-dark); border-radius: var(--radius-sm);
  background: var(--wood); color: #f4e8c8; cursor: pointer; font-size: 13.5px; font-weight: 700;
}
.new-btn:hover { filter: brightness(1.08); }
.new-btn .plus { font-size: 15px; }
.conv-list { display: flex; flex-direction: column; gap: 3px; overflow-y: auto; min-height: 0; }
.conv-item {
  display: flex; align-items: center; gap: 4px; padding: 7px 8px;
  border: 2px solid transparent; border-radius: var(--radius-sm);
  cursor: pointer; font-size: 12px; color: var(--muted);
}
.conv-item:hover { background: var(--panel-2); }
.conv-item.active { background: var(--accent-soft); border-color: var(--accent); color: var(--ink); font-weight: 600; }
.conv-title { flex: 1; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.conv-del {
  border: none; background: transparent; color: var(--line-soft); cursor: pointer;
  font-size: 16px; line-height: 1; padding: 0 2px; visibility: hidden;
}
.conv-item:hover .conv-del { visibility: visible; }
.conv-del:hover { color: #b33; }
.conv-empty { font-size: 12px; color: var(--muted); text-align: center; margin-top: 12px; }

/* ---- 主面板 ---- */
.main {
  flex: 1; min-width: 0; background: var(--panel); border: 3px solid var(--line);
  border-radius: var(--radius); box-shadow: var(--shadow);
  padding: 14px 16px; display: flex; flex-direction: column; min-height: 0;
}
.topbar { display: flex; align-items: center; gap: 12px; margin-bottom: 10px; flex-wrap: wrap; }
.brand {
  flex: 0 0 auto; display: flex; align-items: center; line-height: 0;
}
.brand-logo {
  height: 52px; width: auto; max-width: min(280px, 48vw);
  display: block; object-fit: contain;
  image-rendering: pixelated; image-rendering: crisp-edges;
  border-radius: 4px;
}
.settings { display: flex; gap: 6px; flex: 1; min-width: 200px; }
.settings input, .settings select {
  padding: 8px 10px; border: 2px solid var(--line-soft); border-radius: var(--radius-sm);
  background: #fffdf5; font: inherit; color: var(--ink); outline: none;
}
.settings input { flex: 1; min-width: 0; }
.settings input:focus, .settings select:focus { border-color: var(--accent); background: #fff; }
.settings .model { flex: 0 0 auto; cursor: pointer; }
.settings .custom-model { flex: 0 0 140px; }
/* 记忆面板内总开关 */
.mem-switch-row {
  display: flex; align-items: center; gap: 8px;
  margin: 0 0 10px;
  padding: 8px 10px;
  border: 2px solid var(--line-soft);
  border-radius: var(--radius-sm);
  background: rgba(255,255,255,.7);
  font-size: 13px; font-weight: 800; color: var(--wood-dark);
  cursor: pointer; user-select: none;
}
.mem-switch-row:has(input:checked) {
  border-color: var(--accent); background: var(--accent-soft);
}
.mem-switch-row input { margin: 0; width: 16px; height: 16px; cursor: pointer; }
.auth-btn {
  flex: 0 0 auto; padding: 6px 10px; border: 2px solid var(--line-soft);
  border-radius: var(--radius-sm); background: #fffdf5; font: inherit;
  font-weight: 700; font-size: 12px; cursor: pointer; color: var(--ink);
}
.auth-btn.primary {
  background: var(--wood); color: #f4e8c8; border-color: var(--wood-dark);
}
.auth-btn.ghost { background: transparent; border-color: transparent; color: var(--muted); }
.auth-btn:hover:not(:disabled) { filter: brightness(0.98); }
.auth-btn:disabled { opacity: 0.5; cursor: not-allowed; }
.auth-mask {
  position: fixed; inset: 0; z-index: 50;
  background: rgba(40, 30, 20, 0.45);
  display: flex; align-items: center; justify-content: center;
  padding: 16px;
}
.auth-modal {
  width: min(360px, 100%);
  background: var(--panel);
  border: 3px solid var(--line);
  border-radius: var(--radius);
  box-shadow: var(--shadow);
  padding: 12px 14px 16px;
}
.auth-modal-head {
  display: flex; align-items: center; justify-content: space-between;
  margin-bottom: 8px;
}
.auth-tip { margin: 0 0 10px; font-size: 12px; color: var(--muted); line-height: 1.45; }
.auth-field {
  display: flex; flex-direction: column; gap: 4px;
  font-size: 12px; font-weight: 700; margin-bottom: 8px; color: var(--wood-dark);
}
.auth-field input {
  padding: 8px 10px; border: 2px solid var(--line-soft); border-radius: var(--radius-sm);
  font: inherit; font-weight: 500; background: #fff;
}
.auth-error { margin: 0 0 8px; color: #a03030; font-size: 12px; font-weight: 700; }
.auth-actions { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 4px; }
.auth-actions.col { flex-direction: column; }
.profile-modal { width: min(400px, 100%); max-height: min(86vh, 640px); overflow-y: auto; }
.profile-preview {
  display: flex; align-items: center; gap: 12px;
  margin-bottom: 12px; padding: 8px;
  background: rgba(255,255,255,.55);
  border: 2px solid var(--line-soft);
  border-radius: var(--radius-sm);
}
.profile-preview-img {
  width: 56px; height: 56px; border-radius: 6px;
  border: 2px solid var(--line);
  object-fit: cover;
  image-rendering: pixelated;
  image-rendering: crisp-edges;
}
.profile-preview-name { font-size: 15px; font-weight: 800; color: var(--ink); }
.profile-preview-sub { font-size: 11px; color: var(--muted); margin-top: 2px; }
.profile-avatar-label {
  font-size: 12px; font-weight: 800; color: var(--wood-dark); margin-bottom: 6px;
}
.profile-avatar-grid {
  display: grid;
  grid-template-columns: repeat(3, 1fr);
  gap: 6px;
  margin-bottom: 12px;
  max-height: 220px;
  overflow-y: auto;
  padding: 2px;
}
.profile-avatar-cell {
  aspect-ratio: 1;
  padding: 2px;
  border: 2px solid transparent;
  border-radius: 6px;
  background: #fff;
  cursor: pointer;
  overflow: hidden;
}
.profile-avatar-cell img {
  width: 100%; height: 100%;
  object-fit: cover;
  display: block;
  border-radius: 3px;
  image-rendering: pixelated;
  image-rendering: crisp-edges;
}
.profile-avatar-cell:hover { border-color: var(--line-soft); }
.profile-avatar-cell.on {
  border-color: var(--accent);
  box-shadow: 0 0 0 2px var(--accent-soft);
}
.row.user .who.user-who {
  display: flex; align-items: center; gap: 8px;
  margin-bottom: 4px;
}
.row.user .who.user-who .who-name {
  font-weight: 700; font-size: 12px; color: #ffffff;  /* 用户气泡上：可改成 #f4e8c8 / #fff8e8 等 */
}

@keyframes mem-pulse {
  0%, 100% { box-shadow: none; }
  50% { box-shadow: 0 0 0 3px rgba(255, 200, 180, 0.55); }
}
/* 待确认提示：贴左侧 rail 旁 */
.mem-pending-toast {
  position: fixed;
  left: 140px;
  bottom: 20px;
  z-index: 39;
  max-width: min(280px, calc(100vw - 160px));
  padding: 10px 14px;
  border: 3px solid #8a3030;
  border-radius: var(--radius);
  background: #fff0f0;
  color: #5a2020;
  font: inherit;
  font-size: 13px;
  font-weight: 600;
  cursor: pointer;
  box-shadow: var(--shadow);
  text-align: left;
}
.mem-pending-toast:hover { filter: brightness(0.98); }
.mem-pending-banner {
  margin-bottom: 10px;
  padding: 8px 10px;
  border: 2px solid #c07070;
  border-radius: var(--radius-sm);
  background: #fff5f5;
}
.mem-pending-banner-text {
  font-weight: 800; font-size: 12.5px; margin-bottom: 6px; color: #6a2828;
}
.mem-inject-block {
  margin-bottom: 10px; padding: 8px;
  border: 2px dashed var(--line-soft); border-radius: var(--radius-sm);
  background: rgba(255,255,255,.55);
}
.mem-pick-tag {
  flex: 0 0 auto; font-size: 10px; font-weight: 800;
  padding: 1px 5px; border-radius: 3px; background: #e0e8d8; color: #3a5030;
}
.mem-pick-tag.pick-related { background: #d4e8f8; color: #204060; }
.mem-pick-tag.pick-diversity { background: #f5e0c8; color: #6a4020; }
.mem-pick-tag.pick-all { background: #d8ecd8; color: #2a502a; }
.mem-score { flex: 0 0 auto; font-size: 10px; color: var(--muted); font-variant-numeric: tabular-nums; }
.mem-origin-tag { margin: 0; font-size: 10px; font-weight: 700; color: var(--muted); }
/* 浮窗遮罩：点空白收起（低于浮窗、高于主内容） */
.float-backdrop {
  position: fixed;
  inset: 0;
  z-index: 40;
  background: transparent;
}
/* 小窗：从左侧「我」旁弹出 */
.float-win {
  position: fixed;
  left: 140px;
  bottom: 72px;
  z-index: 41;
  width: min(380px, calc(100vw - 160px));
  max-height: min(62vh, 520px);
  display: flex;
  flex-direction: column;
  border: 3px solid var(--line);
  border-radius: var(--radius);
  box-shadow: 6px 6px 0 rgba(58, 46, 34, 0.2);
  background: var(--panel);
  color: var(--ink);
  font-size: 12.5px;
}
.mem-float { background: #f3f7e8; }
.rag-float { background: #fffdf6; }
.float-win-head {
  flex: 0 0 auto;
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 8px 10px;
  border-bottom: 2px solid var(--line-soft);
  background: rgba(255, 255, 255, 0.45);
}
.float-win-head strong { font-size: 13px; }
.float-win-sub { flex: 1; font-size: 11px; color: var(--muted); font-weight: 500; }
.float-win-close {
  border: none; background: transparent; color: var(--muted);
  font-size: 20px; line-height: 1; cursor: pointer; padding: 0 4px;
}
.float-win-close:hover { color: var(--ink); }
.float-win-body {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  padding: 8px 10px 12px;
}

/* Memory 窗内控件 */
.mem-tip { margin: 0 0 8px; color: var(--muted); line-height: 1.45; font-size: 11.5px; }
.mem-propose-block {
  margin-bottom: 10px; padding: 8px;
  border: 2px dashed var(--line-soft); border-radius: var(--radius-sm);
  background: rgba(255,255,255,.5);
}
.mem-btn-block { width: 100%; justify-content: center; }
.mem-segment-pre {
  margin: 6px 0 0; padding: 6px 8px; max-height: 64px; overflow-y: auto;
  background: #fff; border: 1px solid var(--line-soft); border-radius: 3px;
  white-space: pre-wrap; word-break: break-word; font-family: inherit; font-size: 11px;
  color: var(--ink);
}
.mem-propose-debug { margin-top: 6px; }
.mem-dropped {
  margin: 0; padding: 0; list-style: none;
  display: flex; flex-direction: column; gap: 4px; font-size: 11px; color: var(--muted);
}
.mem-dropped li {
  padding: 4px 6px; background: #fff; border: 1px solid var(--line-soft); border-radius: 3px;
  word-break: break-word;
}
.mem-drop-reason {
  display: inline-block; margin-right: 6px; font-weight: 800; font-size: 10px;
  color: #8a4030; background: #f5e0d8; padding: 0 4px; border-radius: 2px;
}
.mem-hint-tag {
  display: inline-block; margin-left: 6px; font-size: 10px; font-weight: 800;
  padding: 0 5px; border-radius: 3px; background: #e8d4a8; color: #5a4010;
}
.mem-hint-tag.soft { background: #d8e8f0; color: #2a4a60; }
.mem-add-block { display: flex; flex-direction: column; gap: 6px; margin-bottom: 10px; }
.mem-add-row { display: flex; gap: 6px; flex-wrap: wrap; }
.mem-input {
  width: 100%; min-width: 0; padding: 7px 9px;
  border: 2px solid var(--line-soft); border-radius: var(--radius-sm);
  background: #fff; font: inherit; color: var(--ink); outline: none;
  box-sizing: border-box;
}
.mem-input-quote { font-size: 11.5px; }
.mem-input:focus { border-color: var(--accent); }
.mem-btn {
  flex: 0 0 auto; padding: 6px 10px; border: 2px solid var(--line-soft);
  border-radius: var(--radius-sm); background: #fffdf5; font: inherit;
  font-weight: 700; font-size: 12px; cursor: pointer; color: var(--ink);
}
.mem-btn:hover:not(:disabled) { filter: brightness(0.98); border-color: var(--line); }
.mem-btn:disabled { opacity: 0.45; cursor: not-allowed; }
.mem-btn.primary {
  background: var(--wood); color: #f4e8c8; border-color: var(--wood-dark);
}
.mem-btn.ghost { background: transparent; border-color: transparent; color: var(--muted); }
.mem-btn.ghost:hover { color: var(--ink); background: rgba(255,255,255,.5); }
.mem-btn.ghost.danger { color: #a04040; }
.mem-btn.ghost.danger:hover { color: #c03030; background: #fff0f0; }
.mem-tabs {
  display: flex; flex-wrap: wrap; gap: 4px; margin-bottom: 8px;
  border-bottom: 2px solid var(--line-soft); padding-bottom: 6px;
}
.mem-tab {
  border: 2px solid transparent; background: transparent;
  padding: 4px 8px; border-radius: var(--radius-sm);
  font: inherit; font-size: 12px; font-weight: 700; color: var(--muted); cursor: pointer;
  display: inline-flex; align-items: center; gap: 4px;
}
.mem-tab.on {
  color: var(--ink); background: #fff; border-color: var(--line-soft);
}
.mem-badge {
  font-size: 10px; font-weight: 800; padding: 0 5px; border-radius: 8px;
  background: #e8a0a0; color: #5a2020;
}
.mem-badge.soft {
  background: #e0d8d0; color: #5a5048;
}
.mem-list {
  margin: 0; padding: 0; list-style: none;
  display: flex; flex-direction: column; gap: 6px;
}
.mem-list.archived { opacity: 0.92; }
.mem-item {
  display: flex; align-items: center; gap: 6px;
  padding: 6px 8px; background: #fff; border: 1px solid var(--line-soft);
  border-radius: 3px;
}
.mem-item-pending {
  flex-direction: column; align-items: stretch;
  background: #fffef6;
}
.mem-pending-main { display: flex; flex-direction: column; gap: 6px; }
.mem-prompt {
  margin: 0; line-height: 1.45; color: var(--wood-dark); font-size: 12px;
}
.mem-fact-line { margin: 0; font-size: 12px; color: var(--muted); }
.mem-text { flex: 1; min-width: 0; line-height: 1.4; word-break: break-word; }
.mem-text.muted, .muted { color: var(--muted); }
.mem-empty { margin: 4px 0 0; color: var(--muted); line-height: 1.4; }

/* RAG 窗内（沿用原调试样式，去掉占位 margin） */
.rag-debug-body { font-size: 12px; }
.rag-debug-block { margin-top: 8px; }
.rag-debug-block:first-child { margin-top: 0; }
.rag-debug-label {
  font-weight: 700; margin-bottom: 4px;
  display: flex; align-items: center; gap: 8px; flex-wrap: wrap;
}
.rag-debug-meta { margin: 0 0 4px; color: var(--muted); line-height: 1.4; }
.rag-debug-pre {
  margin: 0; padding: 6px 8px; background: #fff; border: 1px solid var(--line-soft);
  border-radius: 3px; white-space: pre-wrap; word-break: break-word;
  max-height: 100px; overflow-y: auto; font-family: inherit; font-size: 12px;
}
.rag-debug-empty, .rag-debug-tip {
  margin: 6px 0 0; color: var(--muted); line-height: 1.4;
}
.rag-debug-tip { font-size: 11px; }
.rag-badge {
  font-size: 10px; font-weight: 700; padding: 1px 6px; border-radius: 3px;
}
.rag-badge.ok { background: var(--accent-soft); color: var(--accent); }
.rag-badge.skip { background: #f0e6d8; color: var(--muted); }
.rag-hits { margin: 6px 0 0; padding: 0; list-style: none; display: flex; flex-direction: column; gap: 6px; }
.rag-hits li {
  display: flex; gap: 8px; align-items: flex-start;
  padding: 6px 8px; background: #fff; border: 1px solid var(--line-soft); border-radius: 3px;
}
.rag-score {
  flex: 0 0 auto; font-weight: 800; font-variant-numeric: tabular-nums;
  min-width: 3.2em;
}
.rag-score.score-hi { color: #2a7a3a; }
.rag-score.score-mid { color: #b07a20; }
.rag-score.score-lo { color: #a05040; }
.rag-hit-text { flex: 1; line-height: 1.4; word-break: break-word; }

/* ---- 人格卡 + 提示同一行（左卡片 / 右提示）---- */
.persona-bar {
  display: flex;
  align-items: stretch;
  gap: 10px;                 /* 卡片区与提示的间距 */
  margin-bottom: 8px;
  min-height: 0;
  overflow: visible;
  position: relative;
  z-index: 3;
}
/* 提示文案：右侧次要区。自己调：flex 占比 / min-width / max-width */
.hint {
  flex: 0 1 30%;             /* 增长|收缩|基准占比 —— 想宽就加大第三个值 */
  min-width: 150px;          /* 最窄能压到多小 */
  max-width: 280px;          /* 最宽上限；不设上限可删掉这行 */
  margin: 0;
  padding: 8px 12px;
  font-size: 13px;
  line-height: 1.45;
  color: var(--muted);
  background: var(--panel-2);
  border: 2px dashed var(--line-soft);
  border-radius: var(--radius-sm);
  display: flex;
  align-items: center;
  /* 与卡片同高内正常折行，尽量读全 */
  overflow: hidden;
}

/* 人格卡列表：左侧主区。自己调：flex 占比 */
.personas {
  flex: 1 1 72%;             /* 占剩余宽度；改 72% 可调与提示的比例 */
  display: flex;
  flex-wrap: nowrap;
  align-items: stretch;
  gap: 5px;                  /* 卡片之间的间距 */
  min-width: 0;
  overflow: visible;
  padding: 1px 0;
}
/* 单卡槽：承载卡片 + skill 下拉 */
.persona-slot {
  position: relative;
  flex: 1 1 0;
  min-width: 0;
  display: flex;
  align-items: stretch;
}
.persona-slot.panel-open {
  z-index: 30;
}
.persona-card {
  position: relative;
  flex: 1 1 auto;
  width: 100%;
  display: flex;
  flex-direction: row;
  /* 头像拉满卡片高度；文字区顶对齐保证跨卡名字同一线 */
  align-items: stretch;
  gap: 0;
  text-align: left;
  min-width: 0;
  /* 左/上下无内边距，立绘贴边更满；右侧给文字留空 */
  padding: 0 8px 0 0;
  border: 2px solid var(--line);
  border-radius: 6px;
  background: linear-gradient(180deg, #fffdf6 0%, var(--tint, var(--panel-2)) 100%);
  cursor: pointer;
  font: inherit;
  color: var(--ink);
  box-shadow: 1px 1px 0 rgba(58, 46, 34, 0.08);
  /* 勿 overflow:hidden，否则裁掉悬停简介 / 角标 */
  transition:
    transform 0.26s cubic-bezier(0.22, 1, 0.36, 1),
    box-shadow 0.26s cubic-bezier(0.22, 1, 0.36, 1),
    border-color 0.18s ease;
  z-index: 1;
}
.persona-card:hover:not(:disabled),
.persona-card:focus-visible:not(:disabled) {
  z-index: 20;
  transform: translateY(-2px) scale(1.02);
  box-shadow: 2px 5px 0 rgba(58, 46, 34, 0.12);
  border-color: var(--wood);
  outline: none;
}
.persona-card:disabled { opacity: .7; cursor: not-allowed; }
.persona-card.active {
  border-color: var(--accent);
  box-shadow: 0 0 0 2px var(--accent-soft);
}
.persona-card.talking { border-color: #3d6aaa; }
.persona-card.panel-open {
  border-color: var(--wood);
  z-index: 31;
  box-shadow: 2px 4px 0 rgba(58, 46, 34, 0.12);
}
.persona-card .order {
  position: absolute; top: -5px; right: -4px; min-width: 15px; height: 15px; padding: 0 3px;
  background: var(--wood-dark); color: #f4e8c8; border: 1px solid #2a2018; border-radius: 3px;
  font-size: 9px; font-weight: 800;
  display: flex; align-items: center; justify-content: center; z-index: 2;
}
/* 有 x 套绝活/绝招：左上小角标 */
.persona-card .skill-badge {
  position: absolute;
  top: -6px;
  left: -4px;
  z-index: 2;
  max-width: calc(100% - 8px);
  padding: 1px 5px;
  background: #3d6aaa;
  color: #f4f0e8;
  border: 1px solid #2a2018;
  border-radius: 3px;
  font-size: 9px;
  font-weight: 800;
  line-height: 1.3;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  pointer-events: none;
}
.card-portrait {
  flex: 0 0 64px;            /* 立绘列宽；想再满可改 68～72 */
  width: 64px;
  min-height: 64px;
  padding: 0;
  margin: 0;
  background: #2a2018;
  /* 贴合卡片左侧圆角（卡片 radius 6 − border 约 2） */
  border-radius: 4px 0 0 4px;
  /* 右侧细线分隔文字区 */
  box-shadow: inset -1px 0 0 #8a7050;
  overflow: hidden;
  align-self: stretch;
  transition: filter 0.2s ease;
}
.persona-card:hover:not(:disabled) .card-portrait,
.persona-card:focus-visible:not(:disabled) .card-portrait {
  filter: brightness(1.05);
}
.persona-art {
  width: 100%;
  height: 100%;
  min-height: 64px;
  display: block;
  border-radius: 0;
  object-fit: cover;
  object-position: top center;
  image-rendering: pixelated;
  image-rendering: crisp-edges;
  background: #e8dcc0;
}
.persona-art.is-photo {
  image-rendering: auto;
  object-position: center center;
}
.card-meta {
  flex: 1 1 auto;
  min-width: 0;
  display: flex;
  flex-direction: column;
  justify-content: flex-start;
  gap: 2px;
  text-align: left;
  padding: 6px 0 6px 8px;
}
.p-name {
  flex: 0 0 auto;
  height: 16px;              /* 固定行高 → 跨卡名字同一水平线 */
  font-size: 12.5px;         /* 略小于 14，默认缩放下 Dr.Vito 等可完整显示 */
  font-weight: 800;
  letter-spacing: .01em;
  color: var(--wood-dark);
  text-align: left;
  line-height: 16px;
  max-width: 100%;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.p-tags {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  justify-content: flex-start;
  gap: 0;
  max-width: 100%;
  text-align: left;
  /* 按最多 3 个关键词预留高度，2 个的卡片不塌陷、不顶偏 */
  height: 39px;              /* 3 × 13px */
  overflow: hidden;
}
.p-tag {
  display: block;
  flex: 0 0 auto;
  height: 13px;
  font-size: 10px;
  color: var(--muted);
  font-weight: 600;
  line-height: 13px;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  max-width: 100%;
}
/* 简介 + 可选方式浮层：贴卡底 0 缝；高度随内容，列表区可滚 */
.card-panel {
  position: absolute;
  left: 0;
  right: 0;
  top: 100%; /* 与卡片间距 0 */
  width: 100%;
  min-width: 168px;
  max-width: min(280px, 92vw);
  z-index: 40;
  padding: 8px;
  box-sizing: border-box;
  text-align: left;
  background: #fffdf8;
  border: 2px solid var(--line);
  border-top: 1px solid var(--line-soft);
  border-radius: 0 0 8px 8px;
  box-shadow: 0 8px 18px rgba(42, 32, 24, 0.14);
  pointer-events: auto;
  display: flex;
  flex-direction: column;
  gap: 6px;
  max-height: min(280px, 50vh);
  overflow: hidden;
}
.p-intro {
  margin: 0;
  font-size: 12px;
  line-height: 1.4;
  color: #4a3c30;
  white-space: pre-wrap;
  flex: 0 1 auto;
  max-height: 5.6em;
  overflow-y: auto;
}
.p-guide {
  margin: 0;
  font-size: 11px;
  line-height: 1.4;
  color: var(--muted);
}
.p-panel-divider {
  height: 0;
  border: 0;
  border-top: 1px dashed var(--line);
  margin: 2px 0;
}
.p-skill-list {
  display: flex;
  flex-direction: column;
  gap: 5px;
  flex: 1 1 auto;
  min-height: 0;
  max-height: 140px;
  overflow-y: auto;
}
.p-skill-opt {
  display: block;
  width: 100%;
  text-align: left;
  padding: 7px 9px;
  border: 1.5px solid var(--line);
  border-radius: 6px;
  background: #fff;
  font: inherit;
  font-size: 12px;
  line-height: 1.35;
  color: var(--ink);
  cursor: pointer;
  transition: border-color 0.15s ease, background 0.15s ease;
}
.p-skill-opt:hover:not(:disabled),
.p-skill-opt:focus-visible:not(:disabled) {
  border-color: var(--wood);
  background: var(--tint, #f6f0e4);
  outline: none;
}
.p-skill-opt:disabled {
  opacity: 0.55;
  cursor: not-allowed;
}

/* ---- 对话区 ---- */
.chat {
  flex: 1; overflow-y: auto; min-height: 0;
  display: flex; flex-direction: column; gap: 10px;
  padding: 10px; background: #fffdf5; border: 3px solid var(--line-soft);
  border-radius: var(--radius);
}
.hero { margin: auto; text-align: center; padding: 16px; }
.hero-frame {
  width: 88px; height: 88px; margin: 0 auto 14px; padding: 4px;
  background: #2a2018; border-radius: 4px; box-shadow: var(--shadow);
}
.hero-art {
  width: 80px; height: 80px; display: block; border-radius: 2px;
  image-rendering: pixelated; image-rendering: crisp-edges;
}
.hero-title { font-size: 22px; font-weight: 800; margin: 0 0 8px; color: var(--wood-dark); }
.hero-sub { font-size: 14px; color: var(--muted); margin: 0; max-width: 320px; margin-inline: auto; }
.row { display: flex; }
.row.user { justify-content: flex-end; }
.bubble {
  padding: 10px 14px; border-radius: 6px; max-width: 78%;
  white-space: pre-wrap; line-height: 1.55; font-size: 14px;
  border: 2px solid var(--line-soft);
}
.row.user .bubble {
  background: var(--wood); color: #f4e8c8; border-color: var(--wood-dark);
  border-bottom-right-radius: 2px;
}
.row.assistant .bubble {
  background: #fffaf0; border-bottom-left-radius: 2px;
}
.who { display: flex; align-items: center; gap: 8px; margin-bottom: 6px; }
.who-art {
  width: 40px; height: 40px; object-fit: cover; object-position: top center;
  border-radius: 3px; border: 2px solid #2a2018; background: #e8dcc0;
  image-rendering: pixelated; image-rendering: crisp-edges; flex: 0 0 auto;
}
.who-art.is-photo {
  image-rendering: auto;
  object-position: center center;
}
.who-name { font-size: 14px; font-weight: 800; color: var(--wood-dark); }

/* ---- 输入 ---- */
.composer {
  display: flex; align-items: flex-end; gap: 10px; margin-top: 10px;
  padding: 8px 8px 8px 14px;
  border: 3px solid var(--line); border-radius: var(--radius);
  background: #fffdf5;
}
.composer:focus-within { border-color: var(--accent); background: #fff; }
.composer textarea {
  flex: 1; border: none; background: transparent; resize: none; outline: none;
  font: inherit; line-height: 1.5; padding: 6px 0; max-height: 140px; color: var(--ink);
}
.send-btn {
  flex: 0 0 auto; width: 40px; height: 40px; border: 3px solid var(--wood-dark);
  border-radius: 4px; background: var(--wood); color: #f4e8c8;
  cursor: pointer; font-size: 18px; font-weight: 800;
  display: flex; align-items: center; justify-content: center;
}
.send-btn:hover:not(:disabled) { filter: brightness(1.08); }
.send-btn:disabled { background: #a09080; border-color: #706050; cursor: not-allowed; }
.send-btn.stop-btn { width: auto; padding-inline: 12px; font-size: 14px; white-space: nowrap; }
.save-status {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px 12px;
  padding: 6px 16px;
  font-size: 13px;
  color: #604941;
  background: #fff5e8;
}
.save-status [role="status"] { display: flex; flex-wrap: wrap; gap: 4px 12px; }
.save-status button {
  border: 1px solid #ad8b71;
  border-radius: 4px;
  background: #fffaf4;
  color: inherit;
  font: inherit;
  cursor: pointer;
}
.legacy-status { margin: 0; padding: 6px 16px; color: #604941; font-size: 12px; }
.reply-status { margin-top: 6px; font-size: 12px; }

@media (max-width: 1200px) {
  /* 中屏：提示再窄一点 */
  .hint { flex: 0 1 24%; min-width: 140px; max-width: 220px; font-size: 12px; padding: 7px 10px; }
  .personas { flex: 1 1 76%; }
  .card-portrait { flex-basis: 56px; width: 56px; }
  .persona-art { min-height: 56px; }
  .p-name { font-size: 12px; height: 15px; line-height: 15px; }
  .p-tag { font-size: 9.5px; height: 12px; line-height: 12px; }
  .p-tags { height: 36px; }   /* 3 × 12px */
}
@media (max-width: 900px) {
  .sidebar { display: none; }
  .persona-bar {
    flex-direction: column;  /* 窄屏上下排：卡片在上、提示在下（跟 DOM 顺序一致） */
    align-items: stretch;
    gap: 6px;
  }
  .hint {
    flex: none;
    min-width: 0;
    max-width: none;
    font-size: 12.5px;
  }
  .personas { flex-wrap: wrap; flex: none; }
  .persona-slot { flex: 1 1 calc(50% - 5px); min-width: 140px; }
  .persona-card { flex: 1 1 auto; min-width: 0; }
  .card-panel { max-width: none; }
  .card-portrait { flex-basis: 60px; width: 60px; }
  .persona-art { min-height: 60px; }
}
</style>
