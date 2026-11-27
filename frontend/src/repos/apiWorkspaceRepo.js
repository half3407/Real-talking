import { apiFetch, readApiError } from '../api/client.js'

export function isWorkspaceRevision(value) {
  return Number.isSafeInteger(value) && value >= 0
}

async function readVersionedResponse(response) {
  if (!response.ok) throw await readApiError(response)
  const result = await response.json()
  if (!isWorkspaceRevision(result?.workspace_revision) ||
      response.headers.get('ETag') !== `"${result.workspace_revision}"`) {
    throw new Error('云端版本确认无效。')
  }
  return result
}

export async function getWorkspace(options) {
  const result = await readVersionedResponse(await apiFetch('/api/me/workspace', options))
  if (!Array.isArray(result.conversations) ||
      result.conversations.some((item) => !item?.id || !Array.isArray(item.messages)) ||
      typeof result.memory?.memory_enabled !== 'boolean' || !Array.isArray(result.memory.items) ||
      result.memory.items.some((item) => !item?.id)) {
    throw new Error('云端工作区格式有误。')
  }
  return result
}

export async function sendMutation(operation, token) {
  const conversationPath = `/api/me/conversations/${encodeURIComponent(operation.id)}`
  const target = {
    upsert: ['PUT', conversationPath],
    delete: ['DELETE', conversationPath],
    memory: ['PUT', '/api/me/memory'],
    import: ['POST', '/api/me/import-local'],
  }[operation.kind]
  const [method, path] = target
  const headers = {
    'If-Match': `"${operation.baseRevision}"`,
    'Idempotency-Key': operation.mutationId,
    ...(operation.body == null ? {} : { 'Content-Type': 'application/json' }),
  }
  const result = await readVersionedResponse(await apiFetch(path, {
    method, token, headers, body: operation.body ?? undefined,
  }))
  // 幂等重放可能返回历史修订号，但确认总是对应当初的基准。
  if (result.mutation_id !== operation.mutationId ||
      result.workspace_revision !== operation.baseRevision + 1) {
    throw new Error('云端确认与待同步改动不匹配。')
  }
  return result
}
