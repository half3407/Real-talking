<script setup>
import { ref, computed, onMounted, nextTick } from 'vue'

// —— 设置:key 只存在浏览器 localStorage,绝不发去后端存库 ——
const apiKey = ref(localStorage.getItem('rt_api_key') || '')
const baseUrl = 'https://api.deepseek.com/v1'

// 模型:下拉选常用的;选"自定义"时可手填任意 OpenAI 兼容模型名
// DeepSeek 现网模型：v4-flash / v4-pro（deepseek-chat 等旧名已弃用）
const modelSelect = ref('deepseek-v4-flash')
const customModel = ref('')
const model = computed(() =>
  modelSelect.value === '__custom__' ? customModel.value.trim() : modelSelect.value
)

// —— RAG 学习调试 + 本轮 hits 缓存（多人格连点复用）——
const ragDebugOn = ref(localStorage.getItem('rt_rag_debug') !== '0')
const lastRagDebug = ref(null)
// 本轮首次检索成功后的 hits；用户再 Enter 或新开/切换对话时清空
const roundRagHits = ref([])
const roundRagQuery = ref('')

function saveRagDebugFlag() {
  localStorage.setItem('rt_rag_debug', ragDebugOn.value ? '1' : '0')
}

function clearRoundRagCache() {
  roundRagHits.value = []
  roundRagQuery.value = ''
}

/**
 * 解析后端 RAG/Tool 调试头，并维护本轮 hits 缓存。
 * - mode=tool_call 且有 hits → 写入 roundRagHits（供下一人格软缓存）
 * - mode=no_tool 且本次是「用户新输入后的点卡」→ 清空缓存（Yuzuha 没搜，不强塞旧资料）
 * - 其它情况保留缓存
 */
function parseRagDebugHeader(res, hadNewUserText) {
  const b64 = res.headers.get('X-Rag-Debug')
  if (!b64) {
    lastRagDebug.value = { reason: '响应无 X-Rag-Debug（请确认后端已重启）', skipped: true, hits: [] }
    return
  }
  try {
    const json = decodeURIComponent(
      Array.from(atob(b64), (c) => '%' + c.charCodeAt(0).toString(16).padStart(2, '0')).join('')
    )
    const info = JSON.parse(json)
    lastRagDebug.value = info
    if (info.mode === 'tool_call' && info.hits && info.hits.length) {
      roundRagHits.value = info.hits.map((h) => ({
        score: h.score,
        text: h.text || '',
        source: h.source || '',
      }))
      if (info.query) roundRagQuery.value = info.query
    } else if (hadNewUserText && info.mode === 'no_tool') {
      // 新用户话 + 模型选择不搜 → 不把上轮资料硬留给后面逻辑混淆；下一人格仍可自己 tool call
      clearRoundRagCache()
    }
  } catch (e) {
    lastRagDebug.value = { reason: '解析调试头失败: ' + e.message, skipped: true, hits: [] }
  }
}

function scoreClass(score) {
  if (score == null) return ''
  if (score >= 0.5) return 'score-hi'
  if (score >= 0.35) return 'score-mid'
  return 'score-lo'
}

// 人格:页面加载时从后端拉列表。点击卡片 = 请这位发言(不再多选排队)
const personas = ref([])           // [{ id, name, emoji, desc }]
// 自「上一条用户消息」以来,各人格被点名次数;>1 时追加「继续深入」指令
const speakCountSinceUser = ref({})  // { gentle: 2, rational: 1 }
const lastRequestedId = ref(null)    // 最近请过谁,卡片高亮用

// 卡片上展示的补充信息(不进 prompt;自我介绍见 LOCAL_OPENERS.intro)
const PERSONA_META = {
  gentle:    { title: '糕点店少女', blurb: '共情 · 不评判' },
  rational:  { title: '心理动力学医生', blurb: '归因 · 微小处方' },
  detective: { title: '私家侦探', blurb: '抓矛盾 · 追诱因' },
  profit:    { title: '战略顾问', blurb: '成本 · 收益 · 筹码' },
  qiang:     { title: '过来人', blurb: '大白话 · 先损后帮' },
}
function personaMeta(id) {
  return PERSONA_META[id] || { title: '好友', blurb: '' }
}
function personaIntro(id) {
  return (LOCAL_OPENERS[id] && LOCAL_OPENERS[id].intro) || ''
}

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
    intro: '我叫 Yuzuha，十六岁，常在家里的糕点店帮忙。说话轻轻的，想先听你把心里话写下来。',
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
    intro: 'Pierce。更在意逻辑、缺口和矛盾；不太接「我好难过」本身——而是会追诱因。',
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
    intro: '在下Mercer。感情我会折算成时间、情绪和机会成本；选项会标收益与风险。',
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
  qiang: {
    // BrotherQiang · 强哥
    intro: '叫我强哥就成。走过南闯过北，嘴上带刺，真出事了不会跟你贫。专治想太多和矫情。',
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
  clearRoundRagCache()
  lastRagDebug.value = null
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
  clearRoundRagCache()
  lastRagDebug.value = null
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
  qiang:     '#eeecff',   // 🧔 BrotherQiang
}
function personaColor(p) {
  if (!p) return '#ffffff'
  return PERSONA_COLORS[p.id] || '#f0f0f0'   // 没配色的人格用浅灰兜底
}

// 静态立绘(已回滚帧动画)
function portraitUrl(personaId, kind = 'card') {
  return `/personas/${personaId}/${kind}.png`
}
function isTalking(personaId) {
  return loading.value && lastRequestedId.value === personaId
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

/**
 * RAG 检索用 query：最后一条 assistant 之后的所有 user 原文，用换行拼接。
 * 无新用户话时返回空（后端跳过检索）。须在 push 空 assistant 之前调用。
 */
function userTextSinceLastAssistant() {
  const list = messages.value
  let lastAsst = -1
  for (let i = 0; i < list.length; i++) {
    if (list[i].role === 'assistant') lastAsst = i
  }
  const parts = []
  for (let i = lastAsst + 1; i < list.length; i++) {
    if (list[i].role === 'user') {
      const t = (list[i].content || '').trim()
      if (t) parts.push(t)
    }
  }
  return parts.join('\n')
}

// 点卡前会作为 rag_query 的预览（随 messages 实时更新）
const pendingRagQuery = computed(() => userTextSinceLastAssistant())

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

// 点名某人格：模型可选 search_knowledge；rag_query/rag_hits 仅作软提示与缓存
async function streamOnePersona(payload, personaId, idx, ragQuery = '') {
  const hadNewUserText = !!(ragQuery && ragQuery.trim())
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
        // 软提示：本轮用户新话（不强制后端 search）
        rag_query: hadNewUserText ? ragQuery.trim() : '',
        // 软缓存：本轮某人已 tool 搜过的 hits（模型可看可不看，也可再 search）
        rag_hits: roundRagHits.value,
      }),
    })
    if (!res.ok) throw new Error('后端返回 ' + res.status)

    parseRagDebugHeader(res, hadNewUserText)

    const reader = res.body.getReader()
    const decoder = new TextDecoder()
    while (true) {
      const { value, done } = await reader.read()
      if (done) break
      messages.value[idx].content += decoder.decode(value, { stream: true })
      if (stick.value) await scrollToBottom()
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
  // 用户有新倾诉 → 本轮旧 hits 作废，等下次点卡重新检索
  clearRoundRagCache()
  stick.value = true
  await scrollToBottom()
  saveConversation()
}

// 尚无用户倾诉:本地开场(零 token)。有用户消息后:点谁谁说;同人第 2+ 次加继续深入
async function requestPersona(personaId) {
  // 防止重复点同一人格时,上一次还没返回就又发起请求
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

  // rag_query 须在 push 空 assistant 之前推导
  const ragQuery = userTextSinceLastAssistant()
  const payload = buildPersonaPayload(persona, n)
  messages.value.push({ role: 'assistant', content: '', persona })
  const idx = messages.value.length - 1
  loading.value = true
  stick.value = true
  await scrollToBottom()

  try {
    await streamOnePersona(payload, personaId, idx, ragQuery)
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
    <!-- 最左:导航栏(logo + 模式 + 头像) -->
    <nav class="rail">
      <div class="rail-logo-wrap" title="Real Talking">
        <img class="rail-logo" src="/logo.png" alt="Real Talking" draggable="false" />
      </div>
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
        <div class="brand" title="Real Talking">
          <img class="brand-logo" src="/logo.png" alt="Real Talking" draggable="false" />
        </div>
        <div class="settings">
          <input v-model="apiKey" @blur="saveKey" type="password"
                 placeholder="你的 DeepSeek API key(只存在本机)" />
          <select v-model="modelSelect" class="model">
            <option value="deepseek-v4-flash">deepseek-v4-flash · 默认</option>
            <option value="deepseek-v4-pro">deepseek-v4-pro</option>
            <option value="__custom__">自定义…</option>
          </select>
          <input v-if="modelSelect === '__custom__'" v-model="customModel" class="custom-model"
                 placeholder="模型名,如 deepseek-v4-flash" />
        </div>
      </header>

      <p class="hint">先写日记再点卡片请人听 · 再点同一人可深入 · 空聊点卡本地开场(不耗 token)</p>

      <!-- RAG 学习面板：对照 query / 是否检索 / 命中分数 -->
      <details class="rag-debug" :open="ragDebugOn">
        <summary class="rag-debug-sum">
          <label class="rag-debug-toggle" @click.stop>
            <input type="checkbox" v-model="ragDebugOn" @change="saveRagDebugFlag" />
            RAG 调试
          </label>
          <span class="rag-debug-hint">学习用 · 看检索差别</span>
        </summary>
        <div v-if="ragDebugOn" class="rag-debug-body">
          <div class="rag-debug-block">
            <div class="rag-debug-label">① 待检索 rag_query（上次 AI 之后的用户话，点卡时送出）</div>
            <pre class="rag-debug-pre">{{ pendingRagQuery || '（空 → 点卡将跳过检索，例如刚听完 AI 又没新输入）' }}</pre>
          </div>
          <div class="rag-debug-block" v-if="lastRagDebug">
            <div class="rag-debug-label">
              ② 上次点卡结果
              <span :class="['rag-badge', lastRagDebug.injected ? 'ok' : 'skip']">
                {{ lastRagDebug.injected ? '已注入 system' : '未注入' }}
              </span>
            </div>
            <p class="rag-debug-meta">
              {{ lastRagDebug.reason }}
              <template v-if="lastRagDebug.mode"> · mode={{ lastRagDebug.mode }}</template>
              · TOP_K={{ lastRagDebug.top_k }}
              · 阈值={{ lastRagDebug.threshold }}
              <template v-if="lastRagDebug.persona_id"> · 人格={{ lastRagDebug.persona_id }}</template>
            </p>
            <pre v-if="lastRagDebug.query" class="rag-debug-pre">query: {{ lastRagDebug.query }}</pre>
            <p v-if="roundRagHits.length && !pendingRagQuery" class="rag-debug-meta">
              本轮缓存 hits：{{ roundRagHits.length }} 条
              <template v-if="roundRagQuery">（来自 query：{{ roundRagQuery.slice(0, 40) }}{{ roundRagQuery.length > 40 ? '…' : '' }}）</template>
              — 无新输入再点卡将 <b>reuse</b>
            </p>
            <ul v-if="lastRagDebug.hits && lastRagDebug.hits.length" class="rag-hits">
              <li v-for="(h, i) in lastRagDebug.hits" :key="i">
                <span :class="['rag-score', scoreClass(h.score)]">{{ h.score }}</span>
                <span class="rag-hit-text">{{ h.text }}</span>
              </li>
            </ul>
            <p v-else class="rag-debug-empty">无命中片段</p>
          </div>
          <p v-else class="rag-debug-empty">点一次人格卡片后，这里会显示检索详情</p>
          <p class="rag-debug-tip">
            对照：mode=tool_call 表示模型调了 search；mode=no_tool 表示直接回。
            Yuzuha 可能不搜；再点 Vito 仍可自己选搜。有缓存时 system 会带「本轮检索缓存」软提示。
          </p>
        </div>
      </details>

      <div class="personas">
        <button v-for="p in personas" :key="p.id" type="button"
                :class="['persona-card', { active: lastRequestedId === p.id, talking: isTalking(p.id) }]"
                :style="{ '--tint': personaColor(p) }"
                :disabled="loading"
                :title="!messages.some(m => m.role === 'user')
                  ? `点 ${p.name}：本地开场，不调用模型`
                  : (speakCountSinceUser[p.id]
                    ? `本轮已请 ${speakCountSinceUser[p.id]} 次，再点将请 ${p.name} 继续深入`
                    : `点 ${p.name} 请他根据当前记录回复`)"
                @click="requestPersona(p.id)">
          <span v-if="speakCountSinceUser[p.id]" class="order">{{ speakCountSinceUser[p.id] }}</span>
          <div class="card-left">
            <div class="card-portrait">
              <img class="persona-art" :src="portraitUrl(p.id, 'card')" :alt="p.name"
                   width="72" height="72" draggable="false" />
            </div>
            <div class="p-name">{{ p.name }}</div>
            <div class="p-tags">{{ personaMeta(p.id).blurb }}</div>
          </div>
          <div class="card-body">
            <p class="p-intro">{{ personaIntro(p.id) }}</p>
          </div>
        </button>
      </div>

      <div class="chat" ref="chatBox" @scroll="onScroll">
        <div v-if="messages.length === 0" class="hero">
          <div class="hero-frame" aria-hidden="true">
            <img class="hero-art" src="/personas/gentle/card.png" alt="" width="80" height="80" draggable="false" />
          </div>
          <h2 class="hero-title">我想我们会一直在</h2>
          <p class="hero-sub">先写下来，再点一位朋友。<br />空着点卡片，他们会先自我介绍并请你开口。</p>
        </div>
        <div v-for="(m, i) in messages" :key="i" :class="['row', m.role]">
          <div class="bubble"
               :style="m.role === 'assistant' && m.persona ? { background: personaColor(m.persona) } : null">
            <div v-if="m.role === 'assistant' && m.persona" class="who">
              <img class="who-art" :src="portraitUrl(m.persona.id, 'card')"
                   :alt="m.persona.name" width="40" height="40" draggable="false" />
              <span class="who-name">{{ m.persona.name }}</span>
            </div>
            {{ m.content || '…' }}
          </div>
        </div>
      </div>

      <form class="composer" @submit.prevent="send">
        <textarea v-model="input" rows="2" :disabled="loading"
                  placeholder="写点真心话(可多段)… Enter 记入日记 · 再点卡片要回复 · Ctrl+Enter 换行"
                  @keydown="onKeydown"></textarea>
        <button class="send-btn" :disabled="loading" :title="loading ? '思考中' : '发送'">
          <span v-if="loading">…</span>
          <span v-else>↑</span>
        </button>
      </form>
    </main>
  </div>
</template>

<!-- 全局重置 -->
<style>
html, body, #app { margin: 0; height: 100%; }
body { background: #c8b89a; }
</style>

<style scoped>
.app, .app * { box-sizing: border-box; }
.app {
  /* 星露谷式木纹 / 羊皮纸 tokens */
  --bg: #c8b89a;
  --bg-deep: #a89070;
  --panel: #f4e8c8;
  --panel-2: #efe0b8;
  --ink: #3a2e22;
  --muted: #7a6a55;
  --line: #5c4a32;
  --line-soft: #b8a078;
  --accent: #3d7a4a;
  --accent-soft: #d4e8c8;
  --wood: #6b5344;
  --wood-dark: #4a3a2e;
  --radius: 6px;
  --radius-sm: 4px;
  --shadow: 4px 4px 0 rgba(58, 46, 34, 0.18);

  display: flex;
  gap: 10px;
  height: 100vh;
  padding: 10px;
  background:
    radial-gradient(ellipse at 20% 0%, rgba(255,255,255,.12), transparent 50%),
    linear-gradient(180deg, #d4c4a0 0%, var(--bg) 40%, var(--bg-deep) 100%);
  color: var(--ink);
  font-family: "Segoe UI", "PingFang SC", "Microsoft YaHei", system-ui, sans-serif;
  font-size: 14.5px;
}

/* ---- 左栏(加宽以容纳横版 logo) ---- */
.rail {
  flex: 0 0 118px; background: var(--wood); border: 3px solid var(--wood-dark);
  border-radius: var(--radius); box-shadow: var(--shadow);
  display: flex; flex-direction: column; align-items: center; gap: 10px;
  padding: 12px 8px 14px;
}
.rail-logo-wrap {
  width: 100%;
  padding: 6px 4px 8px;
  border-bottom: 2px solid rgba(42, 32, 24, 0.35);
  margin-bottom: 2px;
}
.rail-logo {
  width: 100%;
  height: auto;
  min-height: 44px;
  max-height: 72px;
  object-fit: contain;
  object-position: center;
  display: block;
  image-rendering: pixelated;
  image-rendering: crisp-edges;
  border-radius: 4px;
}
.rail-btn {
  width: 100%; max-width: 92px; height: 42px; border: 2px solid transparent; border-radius: 4px;
  background: transparent; cursor: pointer; font-size: 18px;
  display: flex; align-items: center; justify-content: center;
}
.rail-btn:hover:not(:disabled) { background: rgba(255,255,255,.12); }
.rail-btn.active { background: var(--panel); border-color: #2a2018; }
.rail-btn:disabled { opacity: .35; cursor: not-allowed; }
.rail-spacer { flex: 1; }
.rail-avatar {
  width: 40px; height: 40px; border-radius: 4px; border: 2px solid #2a2018;
  background: var(--panel-2); color: var(--muted);
  display: flex; align-items: center; justify-content: center; font-size: 12px; font-weight: 700;
}

/* ---- 侧栏对话列表 ---- */
.sidebar {
  flex: 0 0 200px; background: var(--panel); border: 3px solid var(--line);
  border-radius: var(--radius); box-shadow: var(--shadow);
  padding: 12px; display: flex; flex-direction: column; gap: 8px; min-height: 0;
}
.new-btn {
  display: flex; align-items: center; justify-content: space-between; padding: 10px 12px;
  border: 3px solid var(--wood-dark); border-radius: var(--radius-sm);
  background: var(--wood); color: #f4e8c8; cursor: pointer; font-size: 13.5px; font-weight: 700;
}
.new-btn:hover { filter: brightness(1.08); }
.new-btn .plus { font-size: 15px; }
.conv-list { display: flex; flex-direction: column; gap: 3px; overflow-y: auto; min-height: 0; }
.conv-item {
  display: flex; align-items: center; gap: 6px; padding: 8px 10px;
  border: 2px solid transparent; border-radius: var(--radius-sm);
  cursor: pointer; font-size: 13px; color: var(--muted);
}
.conv-item:hover { background: var(--panel-2); }
.conv-item.active { background: var(--accent-soft); border-color: var(--accent); color: var(--ink); font-weight: 600; }
.conv-title { flex: 1; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.conv-del {
  border: none; background: transparent; color: var(--line-soft); cursor: pointer;
  font-size: 16px; line-height: 1; padding: 0 2px; visibility: hidden;
}
.conv-item:hover .conv-del { visibility: visible; }
.conv-del:hover { color: #b33; }
.conv-empty { font-size: 12px; color: var(--muted); text-align: center; margin-top: 12px; }

/* ---- 主面板 ---- */
.main {
  flex: 1; min-width: 0; background: var(--panel); border: 3px solid var(--line);
  border-radius: var(--radius); box-shadow: var(--shadow);
  padding: 14px 16px; display: flex; flex-direction: column; min-height: 0;
}
.topbar { display: flex; align-items: center; gap: 12px; margin-bottom: 10px; flex-wrap: wrap; }
.brand {
  flex: 0 0 auto; display: flex; align-items: center; line-height: 0;
}
.brand-logo {
  height: 52px; width: auto; max-width: min(280px, 48vw);
  display: block; object-fit: contain;
  image-rendering: pixelated; image-rendering: crisp-edges;
  border-radius: 4px;
}
.settings { display: flex; gap: 6px; flex: 1; min-width: 200px; }
.settings input, .settings select {
  padding: 8px 10px; border: 2px solid var(--line-soft); border-radius: var(--radius-sm);
  background: #fffdf5; font: inherit; color: var(--ink); outline: none;
}
.settings input { flex: 1; min-width: 0; }
.settings input:focus, .settings select:focus { border-color: var(--accent); background: #fff; }
.settings .model { flex: 0 0 auto; cursor: pointer; }
.settings .custom-model { flex: 0 0 140px; }
/* ---- RAG 学习调试面板 ---- */
.rag-debug {
  margin: 0 0 10px;
  border: 2px solid var(--line-soft);
  border-radius: var(--radius-sm);
  background: rgba(255, 253, 245, 0.9);
  font-size: 12px;
  color: var(--ink);
}
.rag-debug-sum {
  list-style: none;
  cursor: pointer;
  padding: 6px 10px;
  display: flex;
  align-items: center;
  gap: 10px;
  font-weight: 700;
  color: var(--wood-dark);
}
.rag-debug-sum::-webkit-details-marker { display: none; }
.rag-debug-toggle {
  display: inline-flex; align-items: center; gap: 6px; cursor: pointer; font-weight: 700;
}
.rag-debug-hint { font-weight: 500; color: var(--muted); font-size: 11px; }
.rag-debug-body { padding: 0 10px 10px; border-top: 1px dashed var(--line-soft); }
.rag-debug-block { margin-top: 8px; }
.rag-debug-label {
  font-weight: 700; margin-bottom: 4px;
  display: flex; align-items: center; gap: 8px; flex-wrap: wrap;
}
.rag-debug-meta { margin: 0 0 4px; color: var(--muted); line-height: 1.4; }
.rag-debug-pre {
  margin: 0; padding: 6px 8px; background: #fff; border: 1px solid var(--line-soft);
  border-radius: 3px; white-space: pre-wrap; word-break: break-word;
  max-height: 88px; overflow-y: auto; font-family: inherit; font-size: 12px;
}
.rag-debug-empty, .rag-debug-tip {
  margin: 6px 0 0; color: var(--muted); line-height: 1.4;
}
.rag-debug-tip { font-size: 11px; }
.rag-badge {
  font-size: 10px; font-weight: 700; padding: 1px 6px; border-radius: 3px;
}
.rag-badge.ok { background: var(--accent-soft); color: var(--accent); }
.rag-badge.skip { background: #f0e6d8; color: var(--muted); }
.rag-hits { margin: 6px 0 0; padding: 0; list-style: none; display: flex; flex-direction: column; gap: 6px; }
.rag-hits li {
  display: flex; gap: 8px; align-items: flex-start;
  padding: 6px 8px; background: #fff; border: 1px solid var(--line-soft); border-radius: 3px;
}
.rag-score {
  flex: 0 0 auto; font-weight: 800; font-variant-numeric: tabular-nums;
  min-width: 3.2em;
}
.rag-score.score-hi { color: #2a7a3a; }
.rag-score.score-mid { color: #b07a20; }
.rag-score.score-lo { color: #a05040; }
.rag-hit-text { flex: 1; line-height: 1.4; word-break: break-word; }

.hint {
  font-size: 12px; color: var(--muted); margin: 0 0 10px;
  padding: 6px 10px; background: var(--panel-2); border: 2px dashed var(--line-soft);
  border-radius: var(--radius-sm);
}

/* ---- 大人格卡片: 立绘 + 信息 + 自我介绍 ---- */
.personas {
  display: grid;
  /* 固定五列同一排；单卡变窄，右侧尽量全给简介 */
  grid-template-columns: repeat(5, minmax(0, 1fr));
  gap: 6px;
  margin-bottom: 8px;
  overflow: visible;
  padding: 0;
}
.persona-card {
  position: relative;
  display: flex; flex-direction: row; align-items: stretch; gap: 5px;
  text-align: left;
  min-width: 0;
  padding: 4px;
  border: 3px solid var(--line);
  border-radius: var(--radius);
  background: linear-gradient(180deg, #fffdf6 0%, var(--tint, var(--panel-2)) 100%);
  cursor: pointer;
  font: inherit; color: var(--ink);
  box-shadow: 3px 3px 0 rgba(58, 46, 34, 0.12);
  transition: transform .12s, box-shadow .12s, border-color .12s;
}
.persona-card:hover:not(:disabled) {
  transform: translate(-1px, -2px);
  box-shadow: 5px 5px 0 rgba(58, 46, 34, 0.16);
  border-color: var(--wood);
}
.persona-card:disabled { opacity: .7; cursor: not-allowed; }
.persona-card.active {
  border-color: var(--accent);
  box-shadow: 0 0 0 2px var(--accent-soft), 3px 3px 0 rgba(61, 122, 74, 0.2);
}
.persona-card.talking { border-color: #3d6aaa; }
.persona-card .order {
  position: absolute; top: -8px; right: -8px; min-width: 22px; height: 22px; padding: 0 5px;
  background: var(--wood-dark); color: #f4e8c8; border: 2px solid #2a2018; border-radius: 4px;
  font-size: 11px; font-weight: 800;
  display: flex; align-items: center; justify-content: center; z-index: 1;
}
.card-left {
  flex: 0 0 auto; width: 72px;
  display: flex; flex-direction: column; align-items: center; gap: 2px;
}
.card-portrait {
  padding: 2px; background: #2a2018; border-radius: 4px;
  box-shadow: inset 0 0 0 2px #8a7050;
}
.persona-art {
  width: 72px; height: 72px; display: block; border-radius: 2px;
  object-fit: cover; object-position: top center;
  image-rendering: pixelated; image-rendering: crisp-edges;
  background: #e8dcc0;
}
.p-name {
  font-size: 11px; font-weight: 800; letter-spacing: .01em;
  color: var(--wood-dark); text-align: center; line-height: 1.15;
  max-width: 100%;
  overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
}
.p-tags {
  font-size: 9px; color: var(--muted); font-weight: 600;
  text-align: center; line-height: 1.2;
}
.card-body {
  flex: 1 1 auto; min-width: 0;
  display: flex; align-items: stretch; /* 右侧铺满，不上下留白 */
}
.p-intro {
  margin: 0;
  flex: 1 1 auto;
  width: 100%;
  min-height: 100%;
  padding: 4px 6px;
  font-size: 13px; line-height: 1.35; color: #4a3c30;
  background: rgba(255,255,255,.6); border: 2px solid var(--line-soft);
  border-radius: 3px;
  overflow: visible;
  white-space: pre-wrap;
  /* 简介贴顶铺满右侧，不垂直居中 */
  display: block;
  box-sizing: border-box;
}

/* ---- 对话区 ---- */
.chat {
  flex: 1; overflow-y: auto; min-height: 0;
  display: flex; flex-direction: column; gap: 10px;
  padding: 10px; background: #fffdf5; border: 3px solid var(--line-soft);
  border-radius: var(--radius);
}
.hero { margin: auto; text-align: center; padding: 16px; }
.hero-frame {
  width: 88px; height: 88px; margin: 0 auto 14px; padding: 4px;
  background: #2a2018; border-radius: 4px; box-shadow: var(--shadow);
}
.hero-art {
  width: 80px; height: 80px; display: block; border-radius: 2px;
  image-rendering: pixelated; image-rendering: crisp-edges;
}
.hero-title { font-size: 22px; font-weight: 800; margin: 0 0 8px; color: var(--wood-dark); }
.hero-sub { font-size: 14px; color: var(--muted); margin: 0; max-width: 320px; margin-inline: auto; }
.row { display: flex; }
.row.user { justify-content: flex-end; }
.bubble {
  padding: 10px 14px; border-radius: 6px; max-width: 78%;
  white-space: pre-wrap; line-height: 1.55; font-size: 14px;
  border: 2px solid var(--line-soft);
}
.row.user .bubble {
  background: var(--wood); color: #f4e8c8; border-color: var(--wood-dark);
  border-bottom-right-radius: 2px;
}
.row.assistant .bubble {
  background: #fffaf0; border-bottom-left-radius: 2px;
}
.who { display: flex; align-items: center; gap: 8px; margin-bottom: 6px; }
.who-art {
  width: 40px; height: 40px; object-fit: cover; object-position: top center;
  border-radius: 3px; border: 2px solid #2a2018; background: #e8dcc0;
  image-rendering: pixelated; image-rendering: crisp-edges; flex: 0 0 auto;
}
.who-name { font-size: 14px; font-weight: 800; color: var(--wood-dark); }

/* ---- 输入 ---- */
.composer {
  display: flex; align-items: flex-end; gap: 10px; margin-top: 10px;
  padding: 8px 8px 8px 14px;
  border: 3px solid var(--line); border-radius: var(--radius);
  background: #fffdf5;
}
.composer:focus-within { border-color: var(--accent); background: #fff; }
.composer textarea {
  flex: 1; border: none; background: transparent; resize: none; outline: none;
  font: inherit; line-height: 1.5; padding: 6px 0; max-height: 140px; color: var(--ink);
}
.send-btn {
  flex: 0 0 auto; width: 40px; height: 40px; border: 3px solid var(--wood-dark);
  border-radius: 4px; background: var(--wood); color: #f4e8c8;
  cursor: pointer; font-size: 18px; font-weight: 800;
  display: flex; align-items: center; justify-content: center;
}
.send-btn:hover:not(:disabled) { filter: brightness(1.08); }
.send-btn:disabled { background: #a09080; border-color: #706050; cursor: not-allowed; }

@media (max-width: 1100px) {
  .personas { grid-template-columns: repeat(5, minmax(0, 1fr)); gap: 4px; }
  .card-left { width: 64px; }
  .persona-art { width: 64px; height: 64px; }
  .p-name { font-size: 10px; }
  .p-intro { font-size: 10.5px; padding: 3px 4px; line-height: 1.3; }
}
@media (max-width: 900px) {
  .sidebar { display: none; }
  /* 窄屏才允许换行，优先保证可读 */
  .personas { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .card-left { width: 72px; }
  .persona-art { width: 72px; height: 72px; }
  .p-intro { font-size: 11px; padding: 4px 5px; }
}
</style>
