/**
 * HTTP 封装：统一 JSON fetch。
 * Phase 1：自动附加 Authorization: Bearer <token>
 */

import { LS, lsGetRaw } from './localStore.js'

function authHeaders() {
  const token = lsGetRaw(LS.TOKEN)
  if (!token) return {}
  return { Authorization: `Bearer ${token}` }
}

/**
 * @param {string} path 如 /api/personas
 * @param {RequestInit & { json?: any }} options
 */
export async function apiFetch(path, options = {}) {
  const { json, headers: extraHeaders, ...rest } = options
  const headers = {
    ...(json !== undefined ? { 'Content-Type': 'application/json' } : {}),
    ...authHeaders(),
    ...extraHeaders,
  }
  const res = await fetch(path, {
    ...rest,
    headers,
    body: json !== undefined ? JSON.stringify(json) : rest.body,
  })
  return res
}

export async function apiGetJson(path) {
  const res = await apiFetch(path)
  if (!res.ok) throw new Error(`GET ${path} → ${res.status}`)
  return res.json()
}

export async function apiPostJson(path, body) {
  const res = await apiFetch(path, { method: 'POST', json: body })
  if (!res.ok) {
    let detail = `POST ${path} → ${res.status}`
    try {
      const j = await res.json()
      if (j.detail) detail = typeof j.detail === 'string' ? j.detail : JSON.stringify(j.detail)
    } catch {
      /* ignore */
    }
    throw new Error(detail)
  }
  const ct = res.headers.get('content-type') || ''
  if (ct.includes('application/json')) return res.json()
  return res
}

export async function apiPutJson(path, body) {
  const res = await apiFetch(path, { method: 'PUT', json: body })
  if (!res.ok) {
    let detail = `PUT ${path} → ${res.status}`
    try {
      const j = await res.json()
      if (j.detail) detail = typeof j.detail === 'string' ? j.detail : JSON.stringify(j.detail)
    } catch {
      /* ignore */
    }
    throw new Error(detail)
  }
  const ct = res.headers.get('content-type') || ''
  if (ct.includes('application/json')) return res.json()
  return res
}
