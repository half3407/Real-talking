import { genId } from '../api/localStore.js'
import { isWorkspaceRevision } from './apiWorkspaceRepo.js'

export function captureMutation(operation, data) {
  let payload = operation.payload
  if (operation.kind === 'memory') payload = data.memory
  if (operation.kind === 'upsert') {
    const conv = data.conversations.find((item) => item.id === operation.id)
    if (conv) {
      payload = {
        id: conv.id, title: conv.title || '', messages: conv.messages || [],
        createdAt: conv.createdAt, updatedAt: conv.updatedAt,
      }
    }
  }
  return {
    kind: operation.kind,
    id: operation.id,
    mutationId: genId(),
    baseRevision: data.pending.length ? null : data.workspaceRevision,
    body: operation.kind === 'delete' ? null : JSON.stringify(payload),
    attempted: false,
  }
}

function appendMutation(pending, mutation) {
  if (mutation.attempted === false && !mutation.legacy && mutation.legacyRevision == null &&
      ['upsert', 'memory'].includes(mutation.kind) && hasValidBody(mutation)) {
    for (let index = pending.length - 1; index >= 0; index--) {
      const previous = pending[index]
      // 已发送请求和导入保持原有顺序，同一会话的删除也是合并边界。
      if (previous.attempted !== false || previous.legacy || previous.legacyRevision != null ||
          !hasValidBody(previous) || previous.kind === 'import' ||
          (previous.kind === 'delete' && previous.id === mutation.id)) break
      if (previous.kind === mutation.kind && previous.id === mutation.id) {
        previous.body = mutation.body
        return
      }
    }
  }
  pending.push(mutation)
}

export function enqueueMutation(operation, data) {
  appendMutation(data.pending, captureMutation(operation, data))
}

export function restoreQueue(data) {
  const restored = []
  for (const [index, operation] of data.pending.entries()) {
    if (operation.mutationId) {
      // 旧版未记录发送状态。队首和已有基准的请求可能已提交，原样保留。
      appendMutation(restored, {
        ...operation,
        attempted: operation.attempted ?? (index === 0 || operation.baseRevision != null),
      })
    } else {
      // 更早的 revision 仅为本机标识，继续等待人工核对。
      restored.push({
        ...captureMutation(operation, data),
        baseRevision: null,
        attempted: true,
        legacy: true,
        legacyRevision: operation.revision,
      })
    }
  }
  data.pending = restored
}

export function hasValidBody(operation) {
  return operation.kind === 'delete' ? typeof operation.id === 'string' && operation.body === null
    : ['upsert', 'memory', 'import'].includes(operation.kind) && typeof operation.body === 'string'
}

export function queueNeedsReview(pending) {
  return pending.length > 0 &&
    (!isWorkspaceRevision(pending[0].baseRevision) || pending.some((item) =>
      item.legacy || item.legacyRevision != null || !hasValidBody(item)
    ))
}

export function rebaseQueue(pending, remote) {
  const present = new Set(remote.conversations.map((item) => item.id))
  const next = []
  for (const operation of pending) {
    if (operation.kind === 'delete' && !present.delete(operation.id)) continue
    if (operation.kind === 'upsert') present.add(operation.id)
    const { kind, id, body } = operation
    appendMutation(next, {
      kind, id, body, mutationId: genId(),
      baseRevision: next.length ? null : remote.workspace_revision,
      attempted: false,
    })
  }
  return next
}
