/**
 * HTTP 封装：统一 JSON fetch。
 * 调用者传入发起请求时的 token。空 token 表示游客。
 */

/**
 * @param {string} path 如 /api/personas
 * @param {RequestInit & { json?: any, token?: string }} options
 */
export async function apiFetch(path, options = {}) {
  const { json, token, headers: extraHeaders, ...rest } = options
  const headers = {
    ...(json !== undefined ? { 'Content-Type': 'application/json' } : {}),
    ...(token ? { Authorization: `Bearer ${token}` } : {}),
    ...extraHeaders,
  }
  const res = await fetch(path, {
    ...rest,
    headers,
    body: json !== undefined ? JSON.stringify(json) : rest.body,
  })
  return res
}

export async function readApiError(response) {
  const payload = await response.json().catch(() => null)
  const detail = payload?.detail
  const message = typeof detail === 'string' ? detail : detail?.message
  return Object.assign(new Error(typeof message === 'string' && message ? message
    : `请求失败（HTTP ${response.status}）`), {
    status: response.status,
    code: detail?.code,
    retryable: detail?.retryable,
    currentRevision: detail?.current_revision,
  })
}

async function jsonRequest(path, options) {
  const res = await apiFetch(path, options)
  if (!res.ok) throw await readApiError(res)
  return res.json()
}

export function apiGetJson(path, options) {
  return jsonRequest(path, options)
}

export function apiPutJson(path, body, options) {
  return jsonRequest(path, { ...options, method: 'PUT', json: body })
}
