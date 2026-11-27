<script setup>
import { computed } from 'vue'

const props = defineProps({
  local: { type: Object, required: true },
  cloud: Object,
  issue: { type: Object, required: true },
  busy: Boolean,
  canResubmit: Boolean,
  error: String,
})
const emit = defineEmits(['close', 'refresh', 'resolve'])

const bases = computed(() => [...new Set(
  props.local.pending.map((item) => item.baseRevision).filter((revision) => revision != null),
)])
const importData = computed(() => {
  const operation = props.local.pending.find((item) => item.kind === 'import')
  return operation?.body ? JSON.parse(operation.body) : null
})
const showMemory = computed(() =>
  importData.value || props.local.pending.some((item) => item.kind === 'memory')
)
const editedIds = computed(() => new Set(props.local.pending
  .filter((item) => item.kind === 'upsert' || item.kind === 'delete')
  .map((item) => item.id)))

function relevantConversations(items) {
  return importData.value ? items : items.filter((item) => editedIds.value.has(item.id))
}

const columns = computed(() => {
  if (!props.cloud) return []
  const imported = importData.value
  return [
    { title: '当前云端', conversations: relevantConversations(props.cloud.conversations),
      memory: props.cloud.memory },
    { title: imported ? '待导入的游客数据' : '本机待同步', conversations: imported?.conversations ??
      relevantConversations(props.local.conversations),
    memory: imported ? { memory_enabled: imported.memory_enabled, items: imported.memory_items }
      : props.local.memory },
  ]
})

const deletions = computed(() => [...editedIds.value].filter((id) =>
  !props.local.conversations.some((item) => item.id === id)
).map((id) => props.cloud?.conversations.find((item) => item.id === id)?.title || id))

function choose(choice) {
  const message = choice === 'local'
    ? '按当前看到的云端版本重新提交这些本机改动？涉及的同一会话、记忆或导入范围可能被覆盖。'
    : '采用当前看到的云端版本，并清除这批本机待同步改动？'
  if (window.confirm(message)) emit('resolve', choice)
}
</script>

<template>
  <div class="review-mask" @click.self="emit('close')">
    <section class="review-dialog" role="dialog" aria-modal="true" aria-label="核对同步改动">
      <header>
        <h2>核对同步改动</h2>
        <button type="button" aria-label="关闭核对" @click="emit('close')">×</button>
      </header>
      <p>{{ issue.message }}</p>
      <p>
        本机基准 {{ bases.length ? bases.join('、') : '未知' }}
        · 云端版本 {{ cloud?.workspace_revision ?? issue.remoteRevision ?? '待拉取' }}
      </p>
      <p v-if="busy" role="status">正在拉取核对快照…</p>
      <p v-if="error" role="alert">{{ error }}</p>
      <p v-if="importData">
        {{ importData.mode === 'replace' ? '本机操作将覆盖云端工作区。' : '本机操作将合并游客数据。' }}
      </p>
      <p v-if="deletions.length">本机待删除的会话：{{ deletions.join('、') }}</p>
      <div v-if="cloud" class="review-columns">
        <section v-for="column in columns" :key="column.title">
          <h3>{{ column.title }}</h3>
          <p v-if="!column.conversations.length">无相关会话</p>
          <details v-for="item in column.conversations" :key="item.id">
            <summary>{{ item.title || '新对话' }} · {{ item.messages.length }} 条消息</summary>
            <p v-for="(message, index) in item.messages" :key="index" class="review-message">
              <b>{{ message.role === 'user' ? '日记' : message.persona?.name || '回复' }}</b>
              {{ message.content }}
            </p>
          </details>
          <template v-if="showMemory">
            <h4>记忆 · {{ column.memory.memory_enabled ? '已开启' : '已关闭' }}</h4>
            <p v-if="!column.memory.items.length">无记忆</p>
            <ul v-else>
              <li v-for="item in column.memory.items" :key="item.id">{{ item.fact_text }}</li>
            </ul>
          </template>
        </section>
      </div>
      <footer>
        <button type="button" :disabled="busy" @click="emit('refresh')">重新拉取云端</button>
        <button type="button" :disabled="busy || !cloud" @click="choose('cloud')">采用云端版本</button>
        <button type="button" :disabled="busy || !cloud || !canResubmit" @click="choose('local')">重新提交本机改动</button>
      </footer>
    </section>
  </div>
</template>

<style scoped>
.review-mask { position: fixed; inset: 0; z-index: 1600; display: grid; place-items: center; background: #33241c70; padding: 12px; }
.review-dialog { width: min(760px, 100%); max-height: 85vh; overflow: auto; padding: 18px; border: 2px solid #745949; border-radius: 12px; background: #fff9ee; color: #41312a; }
.review-dialog header, .review-dialog footer { display: flex; align-items: center; justify-content: space-between; gap: 8px; flex-wrap: wrap; }
.review-dialog h2, .review-dialog h3, .review-dialog h4 { margin: 0 0 8px; }
.review-dialog p, .review-dialog ul { margin: 8px 0; }
.review-columns { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(220px, 100%), 1fr)); gap: 10px; margin: 12px 0; }
.review-columns section { min-width: 0; padding: 10px; border: 1px solid #c6ab99; border-radius: 6px; overflow-wrap: anywhere; }
.review-message { white-space: pre-wrap; }
.review-dialog button { font: inherit; padding: 4px 8px; background: #fffdf6; color: inherit; border: 1px solid #ad8b71; border-radius: 4px; }
.review-dialog button:enabled, .review-dialog summary { cursor: pointer; }
</style>
