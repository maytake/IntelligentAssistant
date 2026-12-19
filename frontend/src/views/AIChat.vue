<template>
  <section class="workspace">
    <aside>
      <el-button type="primary" :icon="Plus" @click="openChat(null)">新建对话</el-button>
      <small>历史对话</small>
      <div class="history">
        <div v-for="c in chats" :key="c.id" class="entry" :class="{ active: current === c.id }">
          <button :title="c.title" @click="openChat(c.id)">{{ c.title }}</button>
          <el-dropdown trigger="click" @command="(cmd) => edit(c, cmd)">
            <el-button text :icon="MoreFilled" aria-label="管理对话" />
            <template #dropdown>
              <el-dropdown-menu>
                <el-dropdown-item command="rename">重命名</el-dropdown-item>
                <el-dropdown-item command="delete">删除</el-dropdown-item>
              </el-dropdown-menu>
            </template>
          </el-dropdown>
        </div>
        <el-button v-if="more" text @click="list(page + 1)">加载更多</el-button>
        <small v-if="!chats.length">暂无历史对话</small>
      </div>
    </aside>
    <main>
      <header>
        AI智能助手 <span>{{ title }}</span>
      </header>
      <div ref="pane" class="messages">
        <el-button v-if="older" text :loading="paging" @click="read(true)">加载更早消息</el-button>
        <div v-if="!items.length && !current" class="intro">
          <el-icon size="32" color="#409eff"><ChatDotRound /></el-icon>
          <h3>你好，今天需要什么帮助？</h3>
          可以查询实验室、设备和预约规则，或告诉我想预约的日期和时间。
        </div>
        <article v-for="m in items" :key="m.id" :class="m.role">
          <div class="bubble">
            <small v-for="(step, i) in m.steps" :key="i">{{ step }} · 已结束</small>
            <div v-if="m.role === 'user'" class="plain">{{ m.content }}</div>
            <div v-else v-html="markdown(m.content)"></div>
            <small v-if="m.status === 'streaming'">{{ m.hint || '正在生成…' }}</small>
            <small v-if="['failed', 'interrupted'].includes(m.status)"
              >回答{{ m.status === 'failed' ? '失败' : '中断' }}，请核对操作记录。</small
            >
            <div v-if="m.booking?.slots?.length" class="slots">
              <el-button
                v-for="slot in m.booking.slots"
                :key="slot"
                plain
                type="primary"
                round
                :disabled="busy || acting || m !== items.at(-1)"
                @click="send($event, slot)"
                >{{ slot }}</el-button
              >
            </div>
            <div v-if="m.action" class="card">
              <strong>{{ m.action.lab_name }} · #{{ m.action.lab_id }}</strong>
              <div v-if="m.action.equipment_id">
                {{ m.action.equipment_name }} · #{{ m.action.equipment_id }}
              </div>
              <p>{{ m.action.date }}　{{ m.action.start_time }} – {{ m.action.end_time }}</p>
              <p v-if="m.action.remark">{{ m.action.remark }}</p>
              <template v-if="m.action.status === 'pending'">
                <el-button :disabled="busy || acting" @click="act(m.action, 'cancel')"
                  >取消</el-button
                >
                <el-button
                  :disabled="busy || acting"
                  type="primary"
                  @click="act(m.action, 'confirm')"
                  >确认预约</el-button
                >
              </template>
              <strong v-else>{{
                m.action.result_id
                  ? '已提交预约 #' + m.action.result_id
                  : m.action.status === 'expired'
                    ? '已过期'
                    : '已取消'
              }}</strong>
            </div>
          </div>
        </article>
      </div>
      <footer>
        <el-input
          v-model="draft"
          type="textarea"
          :rows="3"
          maxlength="6000"
          resize="none"
          placeholder="输入问题，Shift + Enter 换行"
          @keydown.enter.exact.prevent="send"
        />
        <el-button v-if="generating" @click="controller?.abort()">停止</el-button>
        <el-button v-else type="primary" :disabled="busy || acting || !draft.trim()" @click="send"
          >发送</el-button
        >
      </footer>
    </main>
  </section>
</template>

<script setup>
import { ref, computed, reactive, nextTick, onMounted, onBeforeUnmount } from 'vue'
import { useRouter, useRoute } from 'vue-router'
import { ElMessageBox, ElMessage } from 'element-plus'
import { Plus, MoreFilled, ChatDotRound } from '@element-plus/icons-vue'
import { marked } from 'marked'
import DOMPurify from 'dompurify'
import { chatRequest, streamChatAPI } from '@/api/ai'
import { getUserInfo } from '@/utils/auth'

const markdown = (text) => DOMPurify.sanitize(marked.parse(text, { breaks: true }))
const router = useRouter(),
  route = useRoute()
const key = 'ai_last_conversation_' + getUserInfo()?.id
const chats = ref([]),
  items = ref([]),
  current = ref(null),
  title = ref('')
const draft = ref(''),
  pane = ref(),
  page = ref(1),
  more = ref(false),
  older = ref(false)
const loading = ref(true),
  generating = ref(false),
  acting = ref(false),
  paging = ref(false)
const busy = computed(
  () => loading.value || generating.value || items.value.at(-1)?.status === 'streaming'
)
let version = 0,
  listVersion = 0,
  controller,
  poll

function select(id) {
  current.value = id
  localStorage.setItem(key, String(id || 0))
  router.replace({ query: { conversationId: id || undefined } })
}

async function list(n = 1) {
  const seq = ++listVersion
  const rows = await chatRequest('conversations?page=' + n).catch(() => null)
  if (!rows) return
  if (seq !== listVersion) return
  page.value = n
  more.value = rows.length === 30
  chats.value = n === 1 ? rows : [...chats.value, ...rows]
}

function bottom() {
  nextTick(() => {
    if (pane.value) pane.value.scrollTop = pane.value.scrollHeight
  })
}

async function read(previous = false) {
  const seq = version
  if (!current.value) return
  if (previous) paging.value = true
  else loading.value = true
  try {
    const suffix = previous ? '?before_id=' + items.value[0].id : ''
    const data = await chatRequest('conversations/' + current.value + '/messages' + suffix)
    if (seq !== version) return
    title.value = data.title
    older.value = data.messages.length === 30
    if (previous) {
      const height = pane.value.scrollHeight
      items.value.unshift(...data.messages)
      await nextTick()
      if (seq === version) pane.value.scrollTop += pane.value.scrollHeight - height
    } else {
      items.value = data.messages
      bottom()
      clearTimeout(poll)
      if (items.value.at(-1)?.status === 'streaming') poll = setTimeout(() => read(), 2500)
    }
  } catch (e) {
    if (seq === version && e.response?.status === 404) {
      chats.value = chats.value.filter((c) => c.id !== current.value)
      openChat(chats.value[0]?.id || null)
    }
  } finally {
    if (seq === version) {
      if (previous) paging.value = false
      else loading.value = false
    }
  }
}

function leave() {
  version++
  controller?.abort()
  clearTimeout(poll)
}

function openChat(id) {
  leave()
  generating.value = loading.value = paging.value = older.value = false
  items.value = []
  draft.value = ''
  title.value = ''
  select(id)
  if (id) read()
}

onMounted(async () => {
  const seq = version
  await list()
  const last = route.query.conversationId ?? localStorage.getItem(key)
  if (seq === version) openChat(last == null ? chats.value[0]?.id || null : Number(last) || null)
})
onBeforeUnmount(leave)

async function edit(c, cmd) {
  try {
    if (cmd === 'rename') {
      const { value } = await ElMessageBox.prompt('对话标题', '重命名', {
        inputValue: c.title,
        inputPattern: /^.{1,200}$/,
        inputValidator: (v) => !!v?.trim()
      })
      await chatRequest('conversations/' + c.id, 'patch', { title: value.trim() })
      if (current.value === c.id) title.value = value.trim()
    } else {
      await ElMessageBox.confirm('删除后将无法继续访问此对话。', '删除对话', { type: 'warning' })
      await chatRequest('conversations/' + c.id, 'delete')
      if (current.value === c.id) openChat(null)
    }
    await list()
  } catch (e) {
    /* 弹窗已取消或拦截器已提示请求错误 */
  }
}

async function act(a, cmd) {
  acting.value = true
  try {
    Object.assign(a, await chatRequest('actions/' + a.id + '/' + cmd, 'post'))
  } catch {
    await read()
  } finally {
    acting.value = false
  }
}

// 局域网 HTTP 部署下 randomUUID 可能不可用
function requestId() {
  if (crypto.randomUUID) return crypto.randomUUID()
  const bytes = crypto.getRandomValues(new Uint8Array(16))
  bytes[6] = (bytes[6] & 15) | 64
  bytes[8] = (bytes[8] & 63) | 128
  return Array.from(bytes, (b) => b.toString(16).padStart(2, '0')).join('')
}

async function send(event, slot) {
  const message = slot || draft.value.trim()
  if (event?.isComposing || !message || busy.value || acting.value) return
  const seq = version
  const payload = { message, conversation_id: current.value, request_id: requestId() }
  const answer = reactive({
    id: payload.request_id + '-answer',
    role: 'assistant',
    content: '',
    steps: [],
    status: 'streaming'
  })
  items.value.push({ id: payload.request_id + '-question', role: 'user', content: message }, answer)
  if (!slot) draft.value = ''
  generating.value = true
  controller = new AbortController()
  bottom()
  try {
    await streamChatAPI(
      payload,
      (e) => {
        if (seq !== version) return
        if (e.type === 'conversation') {
          select(e.conversation_id)
          title.value ||= message.slice(0, 24)
          list()
        }
        if (e.type === 'status') answer.hint = e.message
        if (e.type === 'tool_start') answer.hint = e.label + '…'
        if (e.type === 'tool_end') {
          answer.steps.push(e.label)
          answer.booking = e.booking
        }
        if (e.type === 'token') {
          answer.content += e.content
          answer.hint = ''
        }
        bottom()
      },
      controller
    )
  } catch (e) {
    if (seq === version)
      ElMessage.warning(e.name === 'AbortError' ? '已停止接收，请核对操作记录' : e.message)
  } finally {
    if (seq === version) {
      generating.value = false
      answer.status = 'interrupted'
      await Promise.allSettled([read(), list()])
    }
  }
}
</script>

<style scoped>
.workspace {
  display: grid;
  grid-template-columns: clamp(185px, 21%, 280px) minmax(0, 1fr);
  height: calc(100dvh - 120px);
  min-height: 460px;
  background: white;
  border: 1px solid #e4e7ed;
  border-radius: 12px;
  overflow: hidden;
  color: #303133;
}
aside,
main {
  display: flex;
  flex-direction: column;
  min-height: 0;
  min-width: 0;
}
aside {
  padding: 18px 12px;
  gap: 18px;
  background: #f6f8fb;
  border-right: 1px solid #e4e7ed;
}
.history,
.messages {
  overflow: auto;
}
.entry {
  display: flex;
  align-items: center;
  border-radius: 7px;
  margin-bottom: 4px;
}
.entry:hover {
  background: #edf0f6;
}
.active {
  background: #e1efff;
  color: #176cc4;
}
.entry > button {
  flex: 1;
  text-align: left;
  border: 0;
  background: none;
  color: inherit;
  cursor: pointer;
  padding: 12px 8px;
  white-space: nowrap;
  text-overflow: ellipsis;
  overflow: hidden;
}
header {
  padding: 18px 24px;
  font-weight: 600;
  border-bottom: 1px solid #ebeef5;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
header span,
small {
  color: #737e90;
  font-size: 13px;
  font-weight: 400;
  margin-left: 8px;
}
small {
  display: block;
  line-height: 2;
}
.messages {
  flex: 1;
  padding: 18px 6%;
}
.intro {
  text-align: center;
  margin-top: 12vh;
  color: #64748b;
  line-height: 1.7;
}
article {
  display: flex;
  margin: 14px 0;
}
.user {
  justify-content: flex-end;
}
.bubble {
  max-width: 84%;
  background: #f5f7fa;
  border-radius: 14px;
  padding: 10px 16px;
  line-height: 1.65;
  overflow-wrap: anywhere;
}
.user .bubble {
  background: #e4f0ff;
  color: #153963;
}
.plain {
  white-space: pre-wrap;
}
.bubble :deep(p) {
  margin: 4px 0;
}
.bubble :deep(pre) {
  overflow: auto;
}
.slots {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin: 10px 0 4px;
}
.slots .el-button {
  margin: 0;
}
.card {
  background: white;
  border: 1px solid #d9e7fa;
  border-radius: 10px;
  padding: 14px;
  margin: 10px 0;
}
footer {
  display: flex;
  align-items: end;
  gap: 12px;
  padding: 16px 5% 24px;
}
@media (max-width: 800px) {
  .workspace {
    grid-template-columns: 1fr;
    grid-template-rows: 110px 1fr;
  }
  aside {
    gap: 5px;
    padding: 5px;
  }
  aside > small {
    display: none;
  }
  .history {
    display: flex;
  }
  .entry {
    min-width: 155px;
  }
}
</style>
