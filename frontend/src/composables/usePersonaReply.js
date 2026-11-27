import { computed, reactive, shallowRef, watch } from 'vue'
import { genId } from '../api/localStore.js'

export function isContextMessage(message) {
  return !message.localOnly && (message.responseState == null || message.responseState === 'complete')
}

export function usePersonaReply({ scope, currentId, messages, appendMessage, onFinish, onTargetLost }) {
  const activeReply = shallowRef(null)
  const loading = computed(() => !!activeReply.value)

  function isCurrentReply(reply) {
    return !!reply && activeReply.value === reply && reply.scope === scope.value &&
      reply.conversationId === currentId.value
  }

  const visibleMessages = computed(() => {
    const reply = activeReply.value
    return isCurrentReply(reply) ? [...messages.value, reply.message] : messages.value
  })

  function startReply(persona) {
    if (activeReply.value || !scope.value || !currentId.value) return null
    const reply = {
      scope: scope.value,
      conversationId: currentId.value,
      controller: new AbortController(),
      message: reactive({ id: genId(), role: 'assistant', content: '', persona, responseState: 'streaming' }),
    }
    activeReply.value = reply
    return reply
  }

  function finishReply(reply, state, detail = '') {
    if (!isCurrentReply(reply)) return
    const label = `【${reply.message.persona.name}】`
    let content = reply.message.content
    if (content.trimStart().startsWith(label)) {
      content = content.trimStart().slice(label.length).trimStart()
    }
    activeReply.value = null
    appendMessage(reply.scope, reply.conversationId, {
      ...reply.message,
      content,
      responseState: state,
      ...(detail ? { responseError: detail } : {}),
    })
    onFinish()
  }

  function stopGeneration({ discard = false } = {}) {
    const reply = activeReply.value
    if (!reply) return
    reply.controller.abort()
    if (discard || !isCurrentReply(reply)) activeReply.value = null
    else finishReply(reply, 'cancelled')
  }

  watch([scope, currentId], () => {
    const reply = activeReply.value
    if (reply && !isCurrentReply(reply)) {
      stopGeneration({ discard: true })
      onTargetLost?.()
    }
  }, { flush: 'sync' })

  return { activeReply, loading, visibleMessages, startReply, isCurrentReply, finishReply, stopGeneration }
}
