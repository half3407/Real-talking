/**
 * Memory 状态与操作（Phase 0：localMemoryRepo）。
 * propose 依赖外部提供的 apiKey / model / getUserText。
 */

import { ref, computed } from 'vue'
import { genId } from '../api/localStore.js'
import { apiFetch } from '../api/client.js'
import * as localMemoryRepo from '../repos/localMemoryRepo.js'
import * as apiMemoryRepo from '../repos/apiMemoryRepo.js'

const MEMORY_FACT_MAX_CHARS = 120
/** 上传池上限；后端再筛选 */
const MEMORY_FACTS_MAX_COUNT = 40

export function buildPromptToUser(source_quote, fact_text) {
  const f = (fact_text || '').trim()
  const q = (source_quote || '').trim()
  if (q) {
    const short = q.length > 48 ? q.slice(0, 48) + '…' : q
    return `关于您提到的「${short}」，我们整理为：${f}。要记入「我的记忆」吗？`
  }
  return `整理为：${f}。要记入「我的记忆」吗？`
}

export function hashSegment(text) {
  const s = (text || '').trim()
  let h = 5381
  for (let i = 0; i < s.length; i++) {
    h = ((h << 5) + h) ^ s.charCodeAt(i)
  }
  return 'seg_' + (h >>> 0).toString(16) + '_' + s.length
}

export function makeMemoryItem({
  fact_text,
  status = 'active',
  origin = 'manual',
  source_quote = '',
  category = '',
  confidence = null,
  action_hint = 'new',
  related_id = null,
  segment_hash = null,
  prompt_to_user = '',
}) {
  const now = Date.now()
  const text = (fact_text || '').trim().slice(0, MEMORY_FACT_MAX_CHARS)
  const quote = (source_quote || '').trim().slice(0, 200)
  const prompt =
    prompt_to_user ||
    (status === 'pending' ? buildPromptToUser(quote, text) : '')
  return {
    id: 'mem_' + genId(),
    status,
    fact_text: text,
    source_quote: quote,
    prompt_to_user: prompt,
    category: category || '',
    confidence,
    origin,
    action_hint: action_hint || 'new',
    related_id: related_id || null,
    segment_hash: segment_hash || null,
    created_at: now,
    updated_at: now,
    resolved_at: status === 'active' || status === 'rejected' ? now : null,
  }
}

/**
 * @param {{ getApiKey: () => string, getBaseUrl: () => string, getModel: () => string, getUserText: () => string, isBusy?: () => boolean }} deps
 */
export function useMemory(deps) {
  const memoryEnabled = ref(localMemoryRepo.loadEnabled())
  const memoryItems = ref([])
  const memFloatOpen = ref(false)
  const memoryTab = ref('active')
  const memoryDraft = ref('')
  const memoryDraftQuote = ref('')
  const memoryEditingId = ref(null)
  const memoryEditText = ref('')
  const memoryProposing = ref(false)
  const lastProposeDebug = ref(null)
  /** 本段已自动/手动 propose 过的 segment_hash，避免连点多卡重复烧 token */
  const lastProposedSegHash = ref('')
  /** 登录后 true：全量 PUT /api/me/memory */
  const cloudSync = ref(false)

  const activeMemoryItems = computed(() =>
    memoryItems.value.filter((m) => m.status === 'active')
  )
  const pendingMemoryItems = computed(() =>
    memoryItems.value.filter((m) => m.status === 'pending')
  )
  const archivedMemoryItems = computed(() =>
    memoryItems.value.filter((m) => m.status === 'archived')
  )
  /** 已忽略：参与 M4 防再问；可撤销 */
  const rejectedMemoryItems = computed(() =>
    memoryItems.value.filter((m) => m.status === 'rejected')
  )
  const memoryItemsForDedupe = computed(() =>
    memoryItems.value.filter(
      (m) =>
        m.status === 'active' ||
        m.status === 'pending' ||
        m.status === 'rejected'
    )
  )
  const pendingMemoryCount = computed(() => pendingMemoryItems.value.length)
  const rejectedMemoryCount = computed(() => rejectedMemoryItems.value.length)

  function setCloudSync(on) {
    cloudSync.value = !!on
  }

  function persistMemoryItems() {
    // 本机缓存（游客真源 / 登录备份）
    localMemoryRepo.saveItems(memoryItems.value)
    localMemoryRepo.saveEnabled(memoryEnabled.value)
    if (cloudSync.value) {
      apiMemoryRepo
        .saveAll({
          memory_enabled: memoryEnabled.value,
          items: memoryItems.value,
        })
        .catch((e) => console.warn('[memory] 云同步失败', e))
    }
  }

  function loadMemoryItems() {
    memoryItems.value = localMemoryRepo.loadItems()
    memoryEnabled.value = localMemoryRepo.loadEnabled()
  }

  function saveMemoryEnabled() {
    localMemoryRepo.saveEnabled(memoryEnabled.value)
    if (memoryEnabled.value) memFloatOpen.value = true
    persistMemoryItems()
  }

  /** 登录后用云端数据覆盖 */
  function hydrateFromCloud({ items, memory_enabled }) {
    memoryItems.value = Array.isArray(items) ? items : []
    if (typeof memory_enabled === 'boolean') {
      memoryEnabled.value = memory_enabled
    }
    localMemoryRepo.saveItems(memoryItems.value)
    localMemoryRepo.saveEnabled(memoryEnabled.value)
  }

  function hydrateGuestFromLocal() {
    setCloudSync(false)
    loadMemoryItems()
  }

  function memoryFactsForChat() {
    if (!memoryEnabled.value) return []
    return activeMemoryItems.value
      .slice(0, MEMORY_FACTS_MAX_COUNT)
      .map((m) => ({
        id: m.id,
        text: (m.fact_text || '').trim().slice(0, MEMORY_FACT_MAX_CHARS),
      }))
      .filter((m) => m.text)
  }

  function clearMemoryDraft() {
    memoryDraft.value = ''
    memoryDraftQuote.value = ''
  }

  function addMemoryActive() {
    if (!memoryEnabled.value) return
    const text = memoryDraft.value.trim()
    if (!text) return
    memoryItems.value = [
      makeMemoryItem({
        fact_text: text,
        status: 'active',
        origin: 'manual',
        source_quote: memoryDraftQuote.value,
      }),
      ...memoryItems.value,
    ]
    clearMemoryDraft()
    memoryTab.value = 'active'
    persistMemoryItems()
  }

  function addMemoryPending() {
    if (!memoryEnabled.value) return
    const text = memoryDraft.value.trim()
    if (!text) return
    memoryItems.value = [
      makeMemoryItem({
        fact_text: text,
        status: 'pending',
        origin: 'manual',
        source_quote: memoryDraftQuote.value,
      }),
      ...memoryItems.value,
    ]
    clearMemoryDraft()
    memoryTab.value = 'pending'
    persistMemoryItems()
  }

  function startEditMemory(item) {
    memoryEditingId.value = item.id
    memoryEditText.value = item.fact_text
  }

  function cancelEditMemory() {
    memoryEditingId.value = null
    memoryEditText.value = ''
  }

  function saveEditMemory(id) {
    const text = memoryEditText.value.trim().slice(0, MEMORY_FACT_MAX_CHARS)
    if (!text) return
    const item = memoryItems.value.find((m) => m.id === id)
    if (!item) return
    item.fact_text = text
    item.updated_at = Date.now()
    if (item.status === 'pending') {
      item.prompt_to_user = buildPromptToUser(item.source_quote, text)
    }
    cancelEditMemory()
    persistMemoryItems()
  }

  /**
   * 确认单条 pending → active。
   * @param {string} id
   * @param {{ skipPersist?: boolean }} opts 批量时 skipPersist，最后统一写盘
   */
  function confirmMemory(id, opts = {}) {
    const item = memoryItems.value.find((m) => m.id === id)
    if (!item || item.status !== 'pending') return
    const text = (item.fact_text || '').trim()
    if (!text) return
    if (item.action_hint === 'update' && item.related_id) {
      const old = memoryItems.value.find((m) => m.id === item.related_id)
      if (old && old.status === 'active') {
        old.status = 'archived'
        old.updated_at = Date.now()
      }
    }
    item.fact_text = text.slice(0, MEMORY_FACT_MAX_CHARS)
    item.status = 'active'
    item.updated_at = Date.now()
    item.resolved_at = Date.now()
    item.prompt_to_user = ''
    if (memoryEditingId.value === id) cancelEditMemory()
    if (!opts.skipPersist) persistMemoryItems()
  }

  /**
   * 忽略 → rejected（参与 M4，相似申请会被挡）。
   * 单条默认二次确认，避免误点；批量已在 rejectAllPending 确认。
   */
  function rejectMemory(id, opts = {}) {
    const item = memoryItems.value.find((m) => m.id === id)
    if (!item || item.status !== 'pending') return
    if (!opts.skipConfirm) {
      const label = (item.fact_text || '').slice(0, 28)
      if (
        !confirm(
          `忽略「${label}${item.fact_text && item.fact_text.length > 28 ? '…' : ''}」？\n` +
            `之后相似内容将不再自动申请。可在「已忽略」里撤销。`
        )
      ) {
        return
      }
    }
    item.status = 'rejected'
    item.updated_at = Date.now()
    item.resolved_at = Date.now()
    if (memoryEditingId.value === id) cancelEditMemory()
    if (!opts.skipPersist) persistMemoryItems()
  }

  /**
   * 撤销忽略：回到申请单 pending，不再被 M4 用「已拒绝」拦截同类。
   * 不直接变 active，仍需你确认记入。
   */
  function unrejectMemory(id) {
    const item = memoryItems.value.find((m) => m.id === id)
    if (!item || item.status !== 'rejected') return
    item.status = 'pending'
    item.updated_at = Date.now()
    item.resolved_at = null
    item.prompt_to_user =
      item.prompt_to_user ||
      buildPromptToUser(item.source_quote || '', item.fact_text || '')
    memoryTab.value = 'pending'
    persistMemoryItems()
  }

  /** M1：一键确认当前全部申请 */
  function confirmAllPending() {
    const ids = pendingMemoryItems.value.map((m) => m.id)
    if (!ids.length) return
    for (const id of ids) confirmMemory(id, { skipPersist: true })
    persistMemoryItems()
  }

  /** M1：一键忽略当前全部申请 → rejected */
  function rejectAllPending() {
    const ids = pendingMemoryItems.value.map((m) => m.id)
    if (!ids.length) return
    if (
      !confirm(
        `确定忽略全部 ${ids.length} 条申请？\n` +
          `将记入「已忽略」，相似内容暂不再自动申请。可在「已忽略」里撤销。`
      )
    ) {
      return
    }
    for (const id of ids) rejectMemory(id, { skipPersist: true, skipConfirm: true })
    persistMemoryItems()
  }

  /** 打开记忆窗并切到申请单（M1 强提示条 / 菜单） */
  function openPendingPanel() {
    if (!memoryEnabled.value) return
    memoryTab.value = 'pending'
    memFloatOpen.value = true
  }

  function archiveMemory(id) {
    const item = memoryItems.value.find((m) => m.id === id)
    if (!item || item.status !== 'active') return
    item.status = 'archived'
    item.updated_at = Date.now()
    if (memoryEditingId.value === id) cancelEditMemory()
    persistMemoryItems()
  }

  function restoreMemory(id) {
    const item = memoryItems.value.find((m) => m.id === id)
    if (!item || item.status !== 'archived') return
    item.status = 'active'
    item.updated_at = Date.now()
    item.resolved_at = Date.now()
    persistMemoryItems()
  }

  /**
   * 从列表彻底删除（仅建议对 archived 使用）。
   * 删除后无法恢复，也不再参与任何比对。
   */
  function deleteMemoryForever(id) {
    const item = memoryItems.value.find((m) => m.id === id)
    if (!item) return
    const label = (item.fact_text || '').slice(0, 24)
    if (!confirm(`彻底删除这条记忆？\n「${label}${item.fact_text && item.fact_text.length > 24 ? '…' : ''}」\n此操作不可恢复。`)) {
      return
    }
    memoryItems.value = memoryItems.value.filter((m) => m.id !== id)
    if (memoryEditingId.value === id) cancelEditMemory()
    persistMemoryItems()
  }

  function toggleMemFloat(closeRag) {
    memFloatOpen.value = !memFloatOpen.value
    if (memFloatOpen.value) closeRag?.()
  }

  /**
   * 对本段用户话调用 propose → 写入申请单。
   * @param {{ silent?: boolean, force?: boolean }} options
   *   silent: 点卡自动触发时 true——不弹 alert、可与聊天并行（不看 isBusy）
   *   force:  true 时忽略「本段已 propose」缓存，强制再抽（手动按钮）
   */
  async function proposeMemoriesFromSegment(options = {}) {
    const silent = !!options.silent
    const force = !!options.force

    if (!memoryEnabled.value) {
      if (!silent) alert('请先打开顶部「记忆」总开关')
      return { ok: false, reason: 'disabled' }
    }
    const apiKey = deps.getApiKey?.() || ''
    const model = deps.getModel?.() || ''
    const baseUrl = deps.getBaseUrl?.() || 'https://api.deepseek.com/v1'
    if (!apiKey) {
      if (!silent) alert('请先填写 API key（抽取会调一次模型）')
      return { ok: false, reason: 'no_key' }
    }
    if (!model) {
      if (!silent) alert('请填写模型名')
      return { ok: false, reason: 'no_model' }
    }
    const userText = deps.getUserText?.() || ''
    if (!userText.trim()) {
      if (!silent) {
        alert('本段没有用户新话可抽取（先 Enter 写日记，或刚听完 AI 还没再写）')
      }
      return { ok: false, reason: 'no_text' }
    }

    const segHash = hashSegment(userText)
    // 同一段用户话：自动路径只抽一次（多人格连点不重复烧 token）
    if (silent && !force && lastProposedSegHash.value === segHash) {
      return { ok: true, reason: 'already_proposed', proposed_n: 0 }
    }
    // 手动点按钮时若正在聊，仍允许抽；自动时也不因 loading 挡住
    if (memoryProposing.value) {
      return { ok: false, reason: 'busy' }
    }
    if (!silent && deps.isBusy?.()) {
      // 手动：聊天进行中可提示，仍允许并行抽取
    }

    memoryProposing.value = true
    lastProposeDebug.value = null
    memoryItems.value = memoryItems.value.filter(
      (m) => !(m.status === 'pending' && m.segment_hash === segHash)
    )
    try {
      const res = await apiFetch('/api/memory/propose', {
        method: 'POST',
        json: {
          api_key: apiKey,
          base_url: baseUrl,
          model,
          user_text: userText,
          segment_hash: segHash,
          memory_enabled: true,
          existing: memoryItemsForDedupe.value.map((m) => ({
            id: m.id,
            status: m.status,
            fact_text: m.fact_text || '',
            source_quote: m.source_quote || '',
          })),
        },
      })
      if (!res.ok) throw new Error('后端返回 ' + res.status)
      const data = await res.json()

      lastProposedSegHash.value = segHash
      const incoming = data.proposed || []
      const nPass = incoming.length
      const nDrop = (data.dropped || []).length
      lastProposeDebug.value = {
        reason:
          (silent ? '（点卡自动）' : '') +
          (data.reason || '') +
          (nPass === 0 && nDrop === 0
            ? ' · 本段未抽出可记事实（模型返回空或置信度不足；可用手填补记）'
            : ''),
        extract_note: data.extract_note || '',
        proposed_n: nPass,
        dropped: data.dropped || [],
        auto: silent,
        empty: nPass === 0,
      }

      if (!incoming.length) {
        // 0 条：不强制弹窗（免烦），但摘要会显示「未抽出」
        if (!silent) {
          memoryTab.value = 'pending'
          memFloatOpen.value = true
        }
        persistMemoryItems()
        return { ok: true, proposed_n: 0 }
      }

      const nowItems = incoming.map((p) =>
        makeMemoryItem({
          fact_text: p.fact_text,
          status: 'pending',
          origin: silent ? 'propose_auto' : 'propose',
          source_quote: p.source_quote || '',
          category: p.category || '',
          confidence: p.confidence ?? null,
          action_hint: p.action_hint || 'new',
          related_id: p.related_id || null,
          segment_hash: segHash,
          prompt_to_user: p.prompt_to_user || '',
        })
      )
      memoryItems.value = [...nowItems, ...memoryItems.value]
      memoryTab.value = 'pending'
      // 有新申请：打开记忆窗角标可见；自动也打开方便确认
      memFloatOpen.value = true
      persistMemoryItems()
      return { ok: true, proposed_n: nowItems.length }
    } catch (e) {
      lastProposeDebug.value = {
        reason: '请求失败: ' + (e.message || e),
        extract_note: '',
        proposed_n: 0,
        dropped: [],
        auto: silent,
      }
      persistMemoryItems()
      if (!silent) alert('生成申请失败：' + (e.message || e))
      return { ok: false, reason: String(e.message || e) }
    } finally {
      memoryProposing.value = false
    }
  }

  return {
    MEMORY_FACT_MAX_CHARS,
    MEMORY_FACTS_MAX_COUNT,
    memoryEnabled,
    memoryItems,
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
    cloudSync,
    setCloudSync,
    loadMemoryItems,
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
    toggleMemFloat,
    proposeMemoriesFromSegment,
    persistMemoryItems,
    hydrateFromCloud,
    hydrateGuestFromLocal,
  }
}
