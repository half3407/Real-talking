/**
 * 游客 Memory 仓库：localStorage。
 * Phase 1–2 将增加 apiMemoryRepo。
 */

import { LS, lsGetJson, lsSetJson, lsGetRaw, lsSetRaw } from '../api/localStore.js'

export function loadEnabled() {
  return lsGetRaw(LS.MEMORY_ENABLED) === '1'
}

export function saveEnabled(on) {
  lsSetRaw(LS.MEMORY_ENABLED, on ? '1' : '0')
}

export function loadItems() {
  const raw = lsGetJson(LS.MEMORY_ITEMS, [])
  return Array.isArray(raw) ? raw : []
}

export function saveItems(items) {
  lsSetJson(LS.MEMORY_ITEMS, items || [])
}
