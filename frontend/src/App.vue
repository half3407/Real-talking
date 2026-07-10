<script setup>
import { ref, computed, onMounted, nextTick } from 'vue'

// —— 设置:key 只存在浏览器 localStorage,绝不发去后端存库 ——
const apiKey = ref(localStorage.getItem('rt_api_key') || '')
const baseUrl = 'https://api.deepseek.com/v1'

// 模型:下拉选常用的;选"自定义"时可手填任意 OpenAI 兼容模型名
const modelSelect = ref('deepseek-chat')
const customModel = ref('')
const model = computed(() =>
  modelSelect.value === '__custom__' ? customModel.value.trim() : modelSelect.value
)

// 人格:页面加载时从后端拉列表。点击卡片 = 请这位发言(不再多选排队)
const personas = ref([])           // [{ id, name, emoji }]
// 自「上一条用户消息」以来,各人格被点名次数;>1 时追加「继续深入」指令
const speakCountSinceUser = ref({})  // { gentle: 2, rational: 1 }
const lastRequestedId = ref(null)    // 最近请过谁,卡片高亮用

function resetSpeakCounts() {
  speakCountSinceUser.value = {}
}

const input = ref('')
const messages = ref([])      // 当前对话的消息;每条:{ role, content, persona? }
const loading = ref(false)
const chatBox = ref(null)
const stick = ref(true)   // 是否"粘"在底部自动跟随;用户往上翻时变 false

// 空会话点卡片:不调 DeepSeek。intro 留给以后卡片旁展示;聊天气泡只随机一条 lines(每人 10 条)
const LOCAL_OPENERS = {
  gentle: {
    // Yuzuha · 十六岁、步行街糕点店
    intro: '我是 Yuzuha，十六岁，常在家附近步行街的糕点店帮忙。说话软软的，想先听你把心里话写下来。',
    lines: [
      '嗯嗯，我在这里哦。今天心里装了什么，想慢慢说给我听吗？不用一次讲完，想到哪写到哪就好呀。',
      '你好呀。店里刚出炉的味道好像还在——我也可以安安静静陪你坐一会儿。有想说的写下来，写完再点我。',
      '没关系哦，不知道从哪开口也很正常。先写一句「我今天有点累」也完全可以。我在听呢。',
      'Yuzuha 在哦。你要是愿意，就像跟邻家朋友讲今天发生的事一样，写给我看吧。',
      '外面步行街好热闹，这里可以安静一点。你想从哪一段开始写都可以，我不会催你。',
      '如果现在只想吐槽一点点，也没关系。先丢一行字上来，我们再一点点展开，好不好？',
      '你不用把自己讲得很完整。碎片、情绪、名字记不清的人……写下来就行，Yuzuha 会接着听。',
      '嗯，我在。写完日记再点我一次，我会认真看完再回你，不着急给大道理哦。',
      '有时候心里乱，是因为话还堵着。先让它们跑到纸上（屏幕上）吧，我在这边等你。',
      '嗨。今天有没有一件小事，让你开心或难受了一下？写给我，我们从那件小事聊起也很好呀。',
    ],
  },
  rational: {
    // Dr. Vito · 心理动力学医生
    intro: '我是 Dr. Vito，心理动力学取向。少鸡汤，多看结构；建议会尽量小而可执行。',
    lines: [
      '你好。你可以先像写病历一样，把最近困扰你的事摊开——不必工整。写完再点我，我们从「你怎么了」开始看。',
      '我在。不急着给结论。请先用你自己的话，描述一件具体的事，或一种反复出现的感受。',
      '空白也没关系，说明你还在组织语言。把想到的片段丢进来就行。准备好被分析时，再叫我。',
      '请尽量写「发生了什么」而不是只写「我好难受」。材料越具体，归因越不容易漂。',
      '你可以按时间线写：起因、你的反应、事后你怎么解释自己。写完点卡片，我再回应。',
      '若你不确定从哪开口，就写最近一次让你情绪明显波动的场景。细节比形容词更有用。',
      '我不会先安慰你。先把事实与感受分开写一点——哪怕两三段。写完再点我。',
      '今天我们从材料开始。请留下：谁、在什么情境、你做了什么、你事后告诉自己什么。',
      '沉默可以。但分析需要文本。准备好时，把草稿丢进输入框并发送，再点这张卡。',
      '……我在。你准备好被认真对待时，开始写。不必完美，完整一点就好。',
    ],
  },
  detective: {
    // Pierce / 代号 X
    intro: 'Pierce。更在意逻辑、缺口和矛盾；不太接「我好难过」本身——会追诱因。',
    lines: [
      '在。先把陈述写清楚：发生了什么、你做了什么、你得到了什么结论。写完点我，我会找缝。',
      '请注意：空案卷我无事可查。先留下记录——时间线、人物、你省略的「没什么」。',
      '你现在沉默，本身也可以是线索。若愿意开口，把最想藏起来的那句也写上。然后点我。',
      '别先总结「我就是不行」。先写可核对的事实：次数、拒绝过什么、答应过什么。',
      '从最近一次冲突或决定写起。谁说了什么，你怎么回应，结果是什么。材料到位再点名。',
      '这里存在一种可能：你还没把关键变量写出来。先写，我再判断缺了哪一块。',
      '我需要前后一致的叙述。自相矛盾没关系——写下来，我正好用来拆。',
      '「就那样」「没什么」请展开成具体事件。否则我只能问：诱因是什么？',
      '案卷第一页可以很乱。乱比空白有用。先倾倒，再点卡片。',
      '准备好了就输入。我会读字，不读气氛。',
    ],
  },
  profit: {
    // Mercer · 利益顾问
    intro: 'Mercer。感情我会折算成时间、情绪和机会成本；选项会标收益与风险。',
    lines: [
      '说。先把处境当一页简报写下来：你在耗什么、想得到什么。写完点我，我按筹码说话。',
      '空盘没法报价。先输入你的成本与诉求——混乱也行，我来理。准备好了再点这张卡。',
      '我不会先哄你。你先把事实摊开，再决定要不要买我的分析。日记写在下面。',
      '用三条写：沉没成本、当前损耗、你真正想最大化的目标。写完点我。',
      '人际关系也可以列：对方能给你什么，你在付什么。先列，再谈策略。',
      '别从「我该不该愧疚」起笔。从「继续下去的收益/风险」起笔。然后点卡片。',
      '简报不需要漂亮，需要可比较。有数字写数字，没数字写频率和时长。',
      'A/B 选择还没成形也没关系。先写你卡住的那个决策点。我来标收益与风险。',
      '时间就是仓位。你最近三周把注意力主要砸在哪了？写清楚再叫我。',
      '材料齐了点我。我会直接，不会陪你绕情绪的远路。',
    ],
  },
  feng: {
    // BrotherQiang · 强哥
    intro: '强哥。走过南闯过北，嘴上带刺，真出事了不会跟你贫。专治想太多和矫情。',
    lines: [
      '哟，来了？别站着干愣，有啥糟心事先打字打出来。打完再点哥，哥再损你两句——顺便给实招。',
      '空着聊天框让我看空气啊？先把事写明白，别整那些虚的。写完点我这张破脸。',
      '嗐，你要我说吧：嘴笨也行，想到哪写哪。哥又不收挂号费。材料齐了点卡片，咱唠。',
      '别整文艺腔，先说人话：跟谁掰了、工作咋了、还是自己跟自己较劲？写出来。',
      '想太多的人我见多了。你先把「你到底卡在哪一步」写清楚，再听哥一句。',
      '先别问人生意义，问今晚吃啥也行——不过你要聊正事，就把正事打全乎了再点我。',
      '矫情可以，但得有素材。把经过写上，哥才知道损你哪句、帮你哪步。',
      '老弟老妹儿，别等灵感。想到一句发一句，发完再点强哥。',
      '真要哭也行，先写。写完点我；要是大事，哥也不跟你贫。',
      '听哥的：先输出，再分析。键盘给你，哥在这。',
    ],
  },
}

function pickLocalOpener(personaId) {
  const pack = LOCAL_OPENERS[personaId]
  if (!pack || !pack.lines || !pack.lines.length) {
    return '我在这儿。你可以先把心里话写下来，写完再点我一次，我会认真回你。'
  }
  // 气泡里只发邀请语，避免每次重复自我介绍（intro 留给以后 UI）
  return pack.lines[Math.floor(Math.random() * pack.lines.length)]
}

// —— 多对话持久化:存一个"对话列表",而不是单段对话 ——
// 每段对话:{ id, title, updatedAt, messages: [...] };再单独记"当前打开的是哪段"
const conversations = ref([])     // 所有对话
const currentId = ref(null)       // 当前对话的 id
const sortedConversations = computed(() =>
  [...conversations.value].sort((a, b) => b.updatedAt - a.updatedAt)   // 最近活跃的排前面
)

function genId() {
  return Date.now().toString(36) + Math.random().toString(36).slice(2, 7)
}
function deriveTitle(msgs) {       // 用第一条用户消息当标题
  const firstUser = msgs.find(m => m.role === 'user')
  if (!firstUser) return '新对话'
  return firstUser.content.replace(/\s+/g, ' ').trim().slice(0, 18) || '新对话'
}
function persistConversations() {
  try { localStorage.setItem('rt_conversations', JSON.stringify(conversations.value)) } catch (e) {}
}
function saveCurrentId() {
  try { localStorage.setItem('rt_current_id', currentId.value || '') } catch (e) {}
}

// 把当前 messages 同步进"当前对话"并存盘。每发一句、每个人格说完都调一次。
function saveConversation() {
  if (!currentId.value) {                 // 还没有当前对话就新建一个
    currentId.value = genId()
    conversations.value.unshift({ id: currentId.value, title: '', updatedAt: Date.now(), messages: messages.value })
    saveCurrentId()
  }
  const conv = conversations.value.find(c => c.id === currentId.value)
  if (conv) {
    conv.messages = messages.value
    conv.updatedAt = Date.now()
    if (!conv.title) conv.title = deriveTitle(messages.value)
  }
  persistConversations()
}

function newConversation() {
  // 当前对话已经是空的,就别再建一堆空白对话了
  const cur = conversations.value.find(c => c.id === currentId.value)
  if (cur && cur.messages.length === 0) return
  const id = genId()
  conversations.value.unshift({ id, title: '', updatedAt: Date.now(), messages: [] })
  currentId.value = id
  messages.value = conversations.value[0].messages
  saveCurrentId()
  persistConversations()
  stick.value = true
  resetSpeakCounts()
  lastRequestedId.value = null
}

function switchConversation(id) {
  if (id === currentId.value || loading.value) return   // 回复进行中不切换
  currentId.value = id
  const conv = conversations.value.find(c => c.id === id)
  messages.value = conv ? conv.messages : []
  saveCurrentId()
  stick.value = true
  resetSpeakCounts()
  lastRequestedId.value = null
  scrollToBottom()
}

function deleteConversation(id) {
  const i = conversations.value.findIndex(c => c.id === id)
  if (i === -1) return
  conversations.value.splice(i, 1)
  if (id === currentId.value) {           // 删的是当前这段 → 切到最近一段或清空
    if (conversations.value.length) {
      const next = sortedConversations.value[0]
      currentId.value = next.id
      messages.value = next.messages
    } else {
      currentId.value = null
      messages.value = []
    }
    saveCurrentId()
    stick.value = true
    scrollToBottom()
  }
  persistConversations()
}

// 每个人格的气泡底色 —— 想改颜色,改这里就行。
// 左边是人格 id(和后端 PERSONAS 的 key 一致),右边是颜色(#RRGGBB 十六进制)
const PERSONA_COLORS = {
  gentle:    '#fbeaf2',   // 🐰 Yuzuha
  rational:  '#fff1e6',   // 👩‍⚕️ Dr. Vito
  detective: '#eef7e9',   // 🕵️ Pierce
  profit:    '#eaf4ff',   // 💰 Mercer
  feng:      '#eeecff',   // 🧔 BrotherQiang
}
function personaColor(p) {
  if (!p) return '#ffffff'
  return PERSONA_COLORS[p.id] || '#f0f0f0'   // 没配色的人格用浅灰兜底
}

function saveKey() {
  localStorage.setItem('rt_api_key', apiKey.value)
}

// 用户滚动时判断:离底部够近(80px 内)就继续自动跟随,否则别打扰他往上看
function onScroll() {
  const el = chatBox.value
  if (!el) return
  stick.value = el.scrollHeight - el.scrollTop - el.clientHeight < 80
}

async function scrollToBottom() {
  await nextTick()
  if (chatBox.value) chatBox.value.scrollTop = chatBox.value.scrollHeight
}

// 本会话里已经出现过的人格 id(+ 当前要点名的),给后端拼"在座名单"
function presentIdsFor(personaId) {
  const ids = new Set()
  for (const m of messages.value) {
    if (m.role === 'assistant' && m.persona && m.persona.id) ids.add(m.persona.id)
  }
  if (personaId) ids.add(personaId)
  return [...ids]
}

function buildTranscript() {
  return messages.value.map(m => {
    const who = m.role === 'user' ? '用户' : (m.persona ? m.persona.name : 'AI')
    return `【${who}】${m.content}`
  }).join('\n')
}

function buildPersonaPayload(persona, continueCount) {
  const speakerName = persona ? persona.name : '你'
  let content =
    '下面是这场多人对话的完整记录,每行开头【】里是说话人(【用户】是真正的用户,其余是在场的 AI):\n\n' +
    buildTranscript() +
    `\n\n现在轮到你以【${speakerName}】的身份发言。只输出你自己要说的话,` +
    '不要加名字前缀,不要替"用户"或其他人说话、复述或续写他们的话。'
  if (continueCount > 1) {
    content +=
      `\n\n（补充指令）这是你在本轮用户倾诉之后的第 ${continueCount} 次发言。` +
      '请基于你上一次的回应继续深入，不要简单重复已说过的安慰或结论；' +
      '可以追问一个具体细节、推进一层分析，或给出更落地的下一步。只输出你自己的话。'
  }
  return [{ role: 'user', content }]
}

// 让一个人格说一轮:把已标注好的历史发给后端,流式写进第 idx 条消息
async function streamOnePersona(payload, personaId, idx) {
  try {
    const res = await fetch('/api/chat', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        messages: payload,
        api_key: apiKey.value,
        base_url: baseUrl,
        model: model.value,
        persona_id: personaId,
        present_ids: presentIdsFor(personaId),
      }),
    })
    if (!res.ok) throw new Error('后端返回 ' + res.status)

    const reader = res.body.getReader()
    const decoder = new TextDecoder()
    while (true) {
      const { value, done } = await reader.read()
      if (done) break
      messages.value[idx].content += decoder.decode(value, { stream: true })
      if (stick.value) await scrollToBottom()   // 只在用户没往上翻时才自动滚
    }
  } catch (e) {
    messages.value[idx].content += `\n[请求失败:${e.message}]`
  }
}

// 回车键的处理:Enter 发送用户日记,Ctrl+Enter 换行,输入法组字中的回车忽略
function onKeydown(e) {
  if (e.key !== 'Enter' || e.isComposing) return
  if (e.ctrlKey) {                 // Ctrl+Enter → 在光标处插入换行
    e.preventDefault()
    const ta = e.target
    const start = ta.selectionStart, end = ta.selectionEnd
    input.value = input.value.slice(0, start) + '\n' + input.value.slice(end)
    nextTick(() => { ta.selectionStart = ta.selectionEnd = start + 1 })
    return
  }
  if (e.shiftKey) return           // Shift+Enter → 交给默认(也是换行),不拦
  e.preventDefault()               // 单独的 Enter → 只记用户消息,不调 AI
  send()
}

// 只把用户话写进对话(像日记),不调用大模型;并重置各人格的「继续深入」计数
async function send() {
  const text = input.value.trim()
  if (!text || loading.value) return

  messages.value.push({ role: 'user', content: text })
  input.value = ''
  resetSpeakCounts()
  stick.value = true
  await scrollToBottom()
  saveConversation()
}

// 尚无用户倾诉:本地开场(零 token)。有用户消息后:点谁谁说;同人第 2+ 次加继续深入
async function requestPersona(personaId) {
  if (loading.value) return
  const persona = personas.value.find(p => p.id === personaId)
  if (!persona) return

  lastRequestedId.value = personaId

  // —— 用户还没写过字:绝不调 DeepSeek,随机本地开场(可反复点换一条) ——
  const hasUserMessage = messages.value.some(m => m.role === 'user')
  if (!hasUserMessage) {
    const content = pickLocalOpener(personaId)
    messages.value.push({ role: 'assistant', content, persona })
    stick.value = true
    await scrollToBottom()
    saveConversation()
    return
  }

  if (!apiKey.value) { alert('请先在上方填入你的 API key'); return }
  if (!model.value) { alert('请填写模型名'); return }

  const n = (speakCountSinceUser.value[personaId] || 0) + 1
  speakCountSinceUser.value = { ...speakCountSinceUser.value, [personaId]: n }

  const payload = buildPersonaPayload(persona, n)
  messages.value.push({ role: 'assistant', content: '', persona })
  const idx = messages.value.length - 1
  loading.value = true
  stick.value = true
  await scrollToBottom()

  try {
    await streamOnePersona(payload, personaId, idx)
    messages.value[idx].content = messages.value[idx].content.replace(/^\s*【[^】]*】\s*/, '')
    saveConversation()
  } finally {
    loading.value = false
  }
}

onMounted(async () => {
  // 1) 恢复对话列表 + 当前对话 id
  try {
    conversations.value = JSON.parse(localStorage.getItem('rt_conversations') || '[]')
  } catch (e) { conversations.value = [] }
  currentId.value = localStorage.getItem('rt_current_id') || null

  // 2) 迁移:把旧版单段对话(rt_messages)转成一段,别让用户丢了
  const legacy = localStorage.getItem('rt_messages')
  if (legacy && conversations.value.length === 0) {
    try {
      const msgs = JSON.parse(legacy)
      if (msgs && msgs.length) {
        const id = genId()
        conversations.value = [{ id, title: deriveTitle(msgs), updatedAt: Date.now(), messages: msgs }]
        currentId.value = id
        persistConversations()
        saveCurrentId()
      }
    } catch (e) {}
    localStorage.removeItem('rt_messages')
  }

  // 3) 载入当前对话的消息
  let cur = conversations.value.find(c => c.id === currentId.value)
  if (!cur && conversations.value.length) {        // 没有有效的当前 id 就用最近一段
    cur = sortedConversations.value[0]
    currentId.value = cur.id
    saveCurrentId()
  }
  if (cur) messages.value = cur.messages
  await scrollToBottom()   // 滚到最新消息(底部)

  // 4) 拉人格列表(只用于展示与点名,不再默认勾选排队)
  try {
    const res = await fetch('/api/personas')
    personas.value = await res.json()
  } catch (e) {
    console.error('拉取人格列表失败,后端开了吗?', e)
  }
})
</script>

<template>
  <div class="app">
    <!-- 最左:窄图标栏(三种模式 + 头像) -->
    <nav class="rail">
      <div class="rail-orb" aria-hidden="true"></div>
      <button class="rail-btn active" type="button" title="多人格圆桌(当前模式)">💬</button>
      <button class="rail-btn" type="button" disabled title="情景描述 · 即将上线">🎭</button>
      <button class="rail-btn" type="button" disabled title="长线深聊 · 即将上线">🌱</button>
      <span class="rail-spacer"></span>
      <div class="rail-avatar" aria-hidden="true">你</div>
    </nav>

    <!-- 中间:最近对话 -->
    <aside class="sidebar">
      <button class="new-btn" type="button" @click="newConversation">
        新对话 <span class="plus">＋</span>
      </button>
      <div class="conv-list">
        <div v-for="c in sortedConversations" :key="c.id"
             :class="['conv-item', { active: c.id === currentId }]"
             @click="switchConversation(c.id)">
          <span class="conv-title">{{ c.title || '新对话' }}</span>
          <button class="conv-del" type="button" title="删除这段对话"
                  @click.stop="deleteConversation(c.id)">×</button>
        </div>
        <p v-if="sortedConversations.length === 0" class="conv-empty">还没有对话</p>
      </div>
    </aside>

    <!-- 右:主聊天面板 -->
    <main class="main">
      <header class="topbar">
        <div class="brand">Real Talking <span>🗣️</span></div>
        <div class="settings">
          <input v-model="apiKey" @blur="saveKey" type="password"
                 placeholder="你的 DeepSeek API key(只存在本机)" />
          <select v-model="modelSelect" class="model">
            <option value="deepseek-chat">deepseek-chat · V3</option>
            <option value="deepseek-reasoner">deepseek-reasoner · R1</option>
            <option value="__custom__">自定义…</option>
          </select>
          <input v-if="modelSelect === '__custom__'" v-model="customModel" class="custom-model"
                 placeholder="模型名,如 gpt-4o-mini" />
        </div>
      </header>

      <p class="hint">先像写日记一样记下想法并发送；再点一位朋友听你说。可再点同一人请他深入；空对话点卡片会本地开场(不耗 token)。</p>
      <div class="personas">
        <button v-for="p in personas" :key="p.id" type="button"
                :class="['persona-card', { active: lastRequestedId === p.id }]"
                :style="{ '--tint': personaColor(p) }"
                :disabled="loading"
                :title="!messages.some(m => m.role === 'user')
                  ? `点 ${p.name}：本地开场，不调用模型`
                  : (speakCountSinceUser[p.id]
                    ? `本轮已请 ${speakCountSinceUser[p.id]} 次，再点将请 ${p.name} 继续深入`
                    : `点 ${p.name} 请他根据当前记录回复`)"
                @click="requestPersona(p.id)">
          <span v-if="speakCountSinceUser[p.id]" class="order">{{ speakCountSinceUser[p.id] }}</span>
          <span class="p-emoji">{{ p.emoji }}</span>
          <span class="p-name">{{ p.name }}</span>
        </button>
      </div>

      <div class="chat" ref="chatBox" @scroll="onScroll">
        <div v-if="messages.length === 0" class="hero">
          <div class="hero-orb" aria-hidden="true"></div>
          <h2 class="hero-title">我想我们会一直在</h2>
          <p class="hero-sub">你可以先写下来，再点我们的其中以为。空着点卡片，他们会先自我介绍并请你开口。</p>
        </div>
        <div v-for="(m, i) in messages" :key="i" :class="['row', m.role]">
          <div class="bubble"
               :style="m.role === 'assistant' && m.persona ? { background: personaColor(m.persona) } : null">
            <div v-if="m.role === 'assistant' && m.persona" class="who">
              <span class="who-emoji">{{ m.persona.emoji }}</span>
              <span class="who-name">{{ m.persona.name }}</span>
            </div>
            {{ m.content || '…' }}
          </div>
        </div>
      </div>

      <form class="composer" @submit.prevent="send">
        <textarea v-model="input" rows="2" :disabled="loading"
                  placeholder="写点真心话(可多段)… Enter 记入日记 · 再点上方人格要回复 · Ctrl+Enter 换行"
                  @keydown="onKeydown"></textarea>
        <button class="send-btn" :disabled="loading" :title="loading ? '思考中' : '发送'">
          <span v-if="loading">…</span>
          <span v-else>↑</span>
        </button>
      </form>
    </main>
  </div>
</template>

<!-- 全局重置:去掉 body 边距,让整页铺满 -->
<style>
html, body, #app { margin: 0; height: 100%; }
body { background: #ececef; }
</style>

<style scoped>
.app, .app * { box-sizing: border-box; }
.app {
  /* —— 设计 tokens:想统一改风格,调这里 —— */
  --bg: #ececef;
  --panel: #ffffff;
  --ink: #1d1d22;
  --muted: #8b8b93;
  --line: #eeeef0;
  --accent: #5b7cfa;
  --accent-soft: #eef2ff;
  --radius: 22px;
  --radius-sm: 14px;
  --shadow: 0 1px 2px rgba(0,0,0,.04), 0 10px 28px rgba(0,0,0,.05);

  display: flex;
  gap: 12px;
  height: 100vh;
  padding: 12px;
  background: var(--bg);
  color: var(--ink);
  font-family: system-ui, -apple-system, "Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif;
  font-size: 15px;
}

/* ---- 最左:图标栏 ---- */
.rail { flex: 0 0 64px; background: var(--panel); border-radius: var(--radius); box-shadow: var(--shadow);
        display: flex; flex-direction: column; align-items: center; gap: 8px; padding: 14px 0; }
.rail-orb { width: 30px; height: 30px; border-radius: 50%; margin-bottom: 6px;
            background: radial-gradient(circle at 32% 30%, #8aa6ff, #5b7cfa 60%, #3550d8); }
.rail-btn { width: 42px; height: 42px; border: none; border-radius: 14px; background: transparent;
            cursor: pointer; font-size: 19px; display: flex; align-items: center; justify-content: center;
            transition: background .15s; }
.rail-btn:hover:not(:disabled) { background: #f3f4f8; }
.rail-btn.active { background: var(--ink); }
.rail-btn:disabled { opacity: .35; cursor: not-allowed; }
.rail-spacer { flex: 1; }
.rail-avatar { width: 34px; height: 34px; border-radius: 50%; background: #eef0f4; color: var(--muted);
               display: flex; align-items: center; justify-content: center; font-size: 13px; }

/* ---- 中间:对话列表 ---- */
.sidebar { flex: 0 0 220px; background: var(--panel); border-radius: var(--radius); box-shadow: var(--shadow);
           padding: 14px; display: flex; flex-direction: column; gap: 10px; min-height: 0; }
.new-btn { display: flex; align-items: center; justify-content: space-between; padding: 11px 14px;
           border: none; border-radius: var(--radius-sm); background: var(--ink); color: #fff;
           cursor: pointer; font-size: 14px; font-weight: 500; }
.new-btn:hover { opacity: .9; }
.new-btn .plus { font-size: 16px; }
.conv-list { display: flex; flex-direction: column; gap: 2px; overflow-y: auto; min-height: 0; }
.conv-item { display: flex; align-items: center; gap: 6px; padding: 9px 11px; border-radius: 11px;
             cursor: pointer; font-size: 13.5px; color: #55555c; }
.conv-item:hover { background: #f5f6f8; }
.conv-item.active { background: var(--accent-soft); color: var(--ink); }
.conv-title { flex: 1; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.conv-del { border: none; background: transparent; color: #bcbcc4; cursor: pointer; font-size: 17px;
            line-height: 1; padding: 0 2px; visibility: hidden; }
.conv-item:hover .conv-del { visibility: visible; }
.conv-del:hover { color: #ec5b5b; }
.conv-empty { font-size: 12.5px; color: #bcbcc4; text-align: center; margin-top: 16px; }

/* ---- 右:主面板 ---- */
.main { flex: 1; min-width: 0; background: var(--panel); border-radius: var(--radius); box-shadow: var(--shadow);
        padding: 18px 22px; display: flex; flex-direction: column; min-height: 0; }
.topbar { display: flex; align-items: center; gap: 14px; margin-bottom: 14px; flex-wrap: wrap; }
.brand { font-size: 18px; font-weight: 650; white-space: nowrap; }
.settings { display: flex; gap: 8px; flex: 1; min-width: 220px; }
.settings input, .settings select { padding: 9px 12px; border: 1px solid var(--line); border-radius: 11px;
            background: #fafafb; font: inherit; color: var(--ink); outline: none; }
.settings input { flex: 1; min-width: 0; }
.settings input:focus, .settings select:focus { border-color: var(--accent); background: #fff; }
.settings .model { flex: 0 0 auto; cursor: pointer; }
.settings .custom-model { flex: 0 0 150px; }
.hint { font-size: 12.5px; color: var(--muted); margin: 0 0 10px; }

/* 人格胶囊 */
.personas { display: flex; flex-wrap: wrap; gap: 8px; margin-bottom: 14px; }
.persona-card { position: relative; display: flex; align-items: center; gap: 8px; padding: 8px 14px 8px 10px;
                border: 1.5px solid var(--line); border-radius: 999px; background: #fff; cursor: pointer;
                font: inherit; color: var(--ink); transition: border-color .15s, background .15s; }
.persona-card:hover { border-color: #d6d6dc; }
.persona-card.active { border-color: transparent; background: var(--tint); box-shadow: 0 0 0 1.5px rgba(0,0,0,.06) inset; }
.persona-card .p-emoji { font-size: 20px; line-height: 1; }
.persona-card .p-name { font-size: 13.5px; font-weight: 500; }
.persona-card .order { position: absolute; top: -6px; left: -6px; width: 19px; height: 19px; background: var(--ink);
                       color: #fff; border-radius: 50%; font-size: 11px; font-weight: 600;
                       display: flex; align-items: center; justify-content: center; }

/* 对话区 */
.chat { flex: 1; overflow-y: auto; min-height: 0; display: flex; flex-direction: column; gap: 12px; padding: 6px 4px; }
.hero { margin: auto; text-align: center; padding: 20px; }
.hero-orb { width: 72px; height: 72px; border-radius: 50%; margin: 0 auto 18px;
            background: radial-gradient(circle at 32% 28%, #9fb6ff, #5b7cfa 58%, #324fd6);
            box-shadow: 0 10px 30px rgba(91,124,250,.35); }
.hero-title { font-size: 26px; font-weight: 650; margin: 0 0 8px; }
.hero-sub { font-size: 15px; color: var(--muted); margin: 0; }
.row { display: flex; }
.row.user { justify-content: flex-end; }
.bubble { padding: 11px 15px; border-radius: 18px; max-width: 76%; white-space: pre-wrap; line-height: 1.55; font-size: 14.5px; }
.row.user .bubble { background: var(--ink); color: #fff; border-bottom-right-radius: 6px; }
.row.assistant .bubble { background: #f5f6f8; border-bottom-left-radius: 6px; }
.who { display: flex; align-items: center; gap: 7px; margin-bottom: 6px; }
.who-emoji { font-size: 22px; line-height: 1; }
.who-name { font-size: 15px; font-weight: 700; color: #3a3a40; }

/* 输入条 */
.composer { display: flex; align-items: flex-end; gap: 10px; margin-top: 12px; padding: 8px 8px 8px 16px;
            border: 1px solid var(--line); border-radius: var(--radius); background: #fafafb; }
.composer:focus-within { border-color: #d6d6dc; background: #fff; }
.composer textarea { flex: 1; border: none; background: transparent; resize: none; outline: none; font: inherit;
                     line-height: 1.5; padding: 6px 0; max-height: 140px; color: var(--ink); }
.send-btn { flex: 0 0 auto; width: 40px; height: 40px; border: none; border-radius: 50%; background: var(--ink);
            color: #fff; cursor: pointer; font-size: 18px; display: flex; align-items: center; justify-content: center; }
.send-btn:disabled { background: #bcbcc4; cursor: not-allowed; }
</style>
