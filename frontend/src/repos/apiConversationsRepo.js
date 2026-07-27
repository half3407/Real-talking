/**
 * 登录态会话：走 /api/me/conversations
 */

import { apiFetch, apiGetJson } from '../api/client.js'

export async function listFull() {
  const data = await apiGetJson('/api/me/conversations')
  return data.conversations || []
}

export async function upsert(conv) {
  const res = await apiFetch(`/api/me/conversations/${encodeURIComponent(conv.id)}`, {
    method: 'PUT',
    json: {
      id: conv.id,
      title: conv.title || '',
      messages: conv.messages || [],
      updatedAt: conv.updatedAt || Date.now(),
      createdAt: conv.createdAt || conv.updatedAt || Date.now(),
    },
  })
  if (!res.ok) {
    const t = await res.text()
    throw new Error(t || `PUT conversation ${res.status}`)
  }
  return res.json()
}

export async function remove(id) {
  const res = await apiFetch(`/api/me/conversations/${encodeURIComponent(id)}`, {
    method: 'DELETE',
  })
  if (!res.ok && res.status !== 404) {
    throw new Error(`DELETE conversation ${res.status}`)
  }
}
