/**
 * 登录态 Memory：走 /api/me/memory
 */

import { apiFetch, apiGetJson } from '../api/client.js'

export async function loadAll() {
  return apiGetJson('/api/me/memory')
}

export async function saveAll({ memory_enabled, items }) {
  const res = await apiFetch('/api/me/memory', {
    method: 'PUT',
    json: {
      memory_enabled,
      items: items || [],
    },
  })
  if (!res.ok) {
    const t = await res.text()
    throw new Error(t || `PUT memory ${res.status}`)
  }
  return res.json()
}
