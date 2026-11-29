<template>
  <div class="AiChatView">
    <header class="chat-header">
      <div class="header-title">
        <span class="ai-mark" aria-hidden="true">AI</span>
        <div>
          <h1>网络诊断助手</h1>
          <p>查流量、看协议，用数据排查网络问题</p>
        </div>
      </div>
      <button
        class="btn"
        type="button"
        :disabled="chat.busy || !chat.hasMessages"
        @click="chat.newThread"
      >
        ＋ 新建会话
      </button>
    </header>

    <div ref="scrollEl" class="conversation" role="log" aria-label="AI 对话记录" @scroll="onScroll">
      <section v-if="!chat.hasMessages" class="welcome">
        <span class="welcome-icon" aria-hidden="true">↗</span>
        <h2>从一个网络问题开始</h2>
        <p>助手会查询真实采集数据，结合设备排名、协议分布与历史趋势进行分析。</p>
        <div class="suggestions">
          <button
            v-for="question in suggestions"
            :key="question.title"
            type="button"
            :disabled="chat.busy"
            @click="submit(question.prompt)"
          >
            <span>{{ question.title }} <i aria-hidden="true">↗</i></span>
            <small>{{ question.description }}</small>
          </button>
        </div>
        <p class="memory-note">支持连续追问，例如：“它昨天同时间段正常吗？”</p>
      </section>

      <article
        v-for="message in chat.messages"
        :key="message.id"
        class="message-row"
        :class="message.role"
      >
        <span class="avatar" aria-hidden="true">{{ message.role === 'user' ? '我' : 'AI' }}</span>
        <div class="message-body">
          <div class="message-name">{{ message.role === 'user' ? '你' : '网络诊断助手' }}</div>
          <details v-if="message.tools.length" class="tool-trace" open>
            <summary>数据查询过程 · {{ message.tools.length }} 项</summary>
            <div
              v-for="tool in message.tools"
              :key="tool.call_id"
              class="tool-step"
              :class="tool.state"
            >
              <span class="status-dot"></span>
              <span
                >{{ tool.label }}<small v-if="tool.detail">{{ tool.detail }}</small></span
              >
              <em>{{ statusLabels[tool.state] }}</em>
            </div>
          </details>
          <p v-if="message.text" class="message-text">{{ message.text }}</p>
          <div v-if="message.cards.length" class="message-cards">
            <AiChartCard v-for="card in message.cards" :key="card.card_id" :card="card" />
          </div>
          <p v-if="message.state === 'streaming'" class="generating" role="status">
            <span></span>正在分析，请稍候…
          </p>
          <p v-if="message.error" class="message-error" role="alert">{{ message.error }}</p>
          <button
            v-if="message.state === 'failed' && !chat.busy"
            class="retry-button"
            type="button"
            @click="retry(message.id)"
          >
            重新分析
          </button>
          <p v-if="message.state === 'cancelled'" class="stopped-note">
            已停止生成，以上内容可能不完整。
          </p>
        </div>
      </article>
    </div>

    <footer class="composer-area">
      <p v-if="chat.error" class="message-error" role="alert">{{ chat.error }}</p>
      <form class="composer" @submit.prevent="submit()">
        <label for="ai-prompt" class="sr-only">向网络诊断助手提问</label>
        <textarea
          id="ai-prompt"
          ref="inputEl"
          v-model="draft"
          rows="2"
          maxlength="4000"
          placeholder="描述你的网络问题，也可以继续追问…"
          :disabled="chat.busy"
          @keydown="onKeydown"
        ></textarea>
        <div class="composer-actions">
          <span>Enter 发送 · Shift + Enter 换行</span>
          <button v-if="chat.generating" class="stop-button" type="button" @click="chat.stop">
            ■ 停止生成
          </button>
          <button v-else class="send-button" type="submit" :disabled="chat.busy || !draft.trim()">
            发送 ↑
          </button>
        </div>
      </form>
      <p class="footer-note">基于采集记录分析，结论供排查参考 · 会话记忆在 AI 服务重启后清除</p>
    </footer>
  </div>
</template>

<script setup lang="ts">
import { nextTick, ref, watch } from 'vue';
import AiChartCard from '../components/ai/AiChartCard.vue';
import { useAiChatStore } from '../stores/ai-chat';

const chat = useAiChatStore();
const draft = ref('');
const scrollEl = ref<HTMLDivElement | null>(null);
const inputEl = ref<HTMLTextAreaElement | null>(null);
const followBottom = ref(true);
const statusLabels = {
  running: '查询中',
  completed: '已完成',
  failed: '失败',
  cancelled: '已停止',
};
const suggestions = [
  {
    title: '是谁在占带宽？',
    description: '定位设备，分析协议与流量趋势',
    prompt: '最近一小时家里网速特别卡，帮我看看是谁在占带宽？',
  },
  {
    title: '查看流量排名',
    description: '看看最近一小时谁的上传最多',
    prompt: '最近一小时上传流量最高的前五台设备是哪些？',
  },
  {
    title: '和昨天相比呢？',
    description: '对比全网同时段流量变化',
    prompt: '最近一小时 WAN 流量和昨天同时间段相比正常吗？',
  },
];

/**
 * @description: 保留用户主动向上阅读的位置，新问题主动滚动到底部
 */
function onScroll(): void {
  const element = scrollEl.value;
  if (element)
    followBottom.value = element.scrollHeight - element.scrollTop - element.clientHeight < 100;
}

/**
 * @description: 发送输入或建议问题，结束后恢复输入焦点
 */
async function submit(question = draft.value): Promise<void> {
  if (chat.busy || !question.trim()) return;
  draft.value = '';
  followBottom.value = true;
  await chat.send(question);
  await nextTick();
  inputEl.value?.focus();
}

/**
 * @description: 中文输入法选词不发送，Shift Enter 保留换行
 */
function onKeydown(event: KeyboardEvent): void {
  if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) {
    event.preventDefault();
    void submit();
  }
}

/**
 * @description: 使用失败回答前的原问题发起新一轮查询
 */
function retry(messageId: string): void {
  const INDEX = chat.messages.findIndex((message) => message.id === messageId);
  const question = chat.messages[INDEX - 1];
  if (question?.role === 'user') void submit(question.text);
}

watch(
  () => chat.messages,
  async () => {
    await nextTick();
    if (followBottom.value && scrollEl.value)
      scrollEl.value.scrollTop = scrollEl.value.scrollHeight;
  },
  { deep: true, flush: 'post' }
);
</script>

<style scoped>
.AiChatView {
  display: flex;
  flex-direction: column;
  height: calc(100dvh - 104px);
  min-height: 520px;
  max-width: 1040px;
  margin: 0 auto;
  border: 1px solid #e2e8f0;
  border-radius: 14px;
  background: #fff;
  overflow: hidden;
  box-shadow: 0 8px 32px #1e293b05;
}
.chat-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 20px 24px;
  gap: 12px;
  border-bottom: 1px solid #edf0f4;
}
.header-title {
  display: flex;
  align-items: center;
  gap: 12px;
}
.ai-mark {
  display: grid;
  place-items: center;
  width: 40px;
  height: 40px;
  border-radius: 11px;
  background: #eff6ff;
  color: #2563eb;
  font-size: 15px;
  font-weight: 700;
}
.header-title h1 {
  font-size: 17px;
  margin: 0 0 5px;
}
.header-title p {
  color: #64748b;
  font-size: 12px;
  margin: 0;
}
.conversation {
  flex: 1;
  overflow-y: auto;
  overscroll-behavior: contain;
  padding: 28px;
  min-height: 0;
  scroll-behavior: auto;
}
.welcome {
  max-width: 760px;
  padding: 38px 16px;
  margin: auto;
  text-align: center;
}
.welcome-icon {
  display: inline-grid;
  place-items: center;
  width: 54px;
  height: 54px;
  margin-bottom: 12px;
  background: #eff6ff;
  border-radius: 16px;
  color: #2563eb;
  font-size: 30px;
}
.welcome h2 {
  font-size: 23px;
  font-weight: 600;
}
.welcome p {
  color: #64748b;
  font-size: 13px;
  line-height: 1.8;
}
.suggestions {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 12px;
  margin-top: 28px;
}
.suggestions button {
  padding: 18px 14px;
  text-align: left;
  background: #fff;
  border: 1px solid #e2e8f0;
  border-radius: 10px;
  cursor: pointer;
}
.suggestions button:hover {
  border-color: #93b4f5;
  background: #f8fbff;
}
.suggestions span {
  display: flex;
  justify-content: space-between;
  color: #334155;
  font-size: 13px;
  font-weight: 600;
}
.suggestions i {
  color: #94a3b8;
  font-style: normal;
}
.suggestions small {
  display: block;
  color: #64748b;
  font-size: 11px;
  line-height: 1.7;
  margin-top: 9px;
}
.welcome .memory-note {
  margin-top: 22px;
  font-size: 12px;
  color: #94a3b8;
}
.message-row {
  display: flex;
  gap: 12px;
  margin-bottom: 28px;
}
.avatar {
  display: grid;
  place-items: center;
  flex-shrink: 0;
  width: 32px;
  height: 32px;
  border-radius: 9px;
  background: #eff6ff;
  color: #2563eb;
  font-size: 11px;
  font-weight: 700;
}
.user .avatar {
  background: #f1f5f9;
  color: #64748b;
}
.message-body {
  flex: 1;
  min-width: 0;
}
.message-name {
  color: #64748b;
  font-size: 11px;
  margin: 3px 0 10px;
}
.message-text {
  margin: 0;
  font-size: 14px;
  line-height: 1.9;
  color: #334155;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}
.user .message-text {
  display: inline-block;
  background: #f1f5f9;
  border-radius: 0 10px 10px;
  padding: 10px 14px;
}
.tool-trace {
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  margin-bottom: 14px;
  padding: 10px 12px;
  background: #fafcfe;
  font-size: 12px;
}
.tool-trace summary {
  color: #64748b;
  cursor: pointer;
}
.tool-step {
  display: flex;
  align-items: center;
  gap: 9px;
  padding-top: 11px;
  color: #475569;
}
.tool-step small {
  display: block;
  color: #b45309;
  margin-top: 4px;
}
.tool-step em {
  font-size: 11px;
  margin-left: auto;
  white-space: nowrap;
  color: #94a3b8;
  font-style: normal;
}
.status-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: #94a3b8;
  flex-shrink: 0;
}
.completed .status-dot {
  background: #059669;
}
.running .status-dot {
  background: #2563eb;
  animation: pulse 1.3s infinite;
}
.failed .status-dot {
  background: #dc2626;
}
.message-cards {
  display: grid;
  gap: 12px;
  margin-top: 16px;
}
.generating {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 12px;
  color: #64748b;
  margin-bottom: 0;
}
.generating span {
  width: 6px;
  height: 6px;
  background: #2563eb;
  border-radius: 50%;
  animation: pulse 1.3s infinite;
}
.message-error {
  font-size: 13px;
  color: #b91c1c;
  line-height: 1.7;
}
.stopped-note {
  font-size: 12px;
  color: #94a3b8;
}
.retry-button {
  border: 0;
  background: none;
  color: #2563eb;
  padding: 0;
  cursor: pointer;
  font-size: 12px;
}
.composer-area {
  padding: 12px 24px 14px;
  border-top: 1px solid #edf0f4;
  background: #fff;
}
.composer {
  border: 1px solid #dbe3ed;
  border-radius: 10px;
  padding: 12px;
}
.composer:focus-within {
  border-color: #93b4f5;
  box-shadow: 0 0 0 3px #eff6ff;
}
.composer textarea {
  width: 100%;
  resize: none;
  border: 0;
  outline: none;
  background: transparent;
  font: inherit;
  font-size: 13px;
  line-height: 1.7;
  color: #334155;
}
.composer textarea::placeholder {
  color: #94a3b8;
}
.composer-actions {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-top: 6px;
}
.composer-actions span {
  color: #94a3b8;
  font-size: 11px;
}
.send-button,
.stop-button {
  border: 0;
  border-radius: 6px;
  padding: 8px 16px;
  cursor: pointer;
  font-size: 12px;
}
.send-button {
  background: #2563eb;
  color: #fff;
}
.stop-button {
  background: #f1f5f9;
  color: #475569;
}
button:disabled {
  cursor: not-allowed;
  opacity: 0.5;
}
.footer-note {
  margin: 10px 0 0;
  text-align: center;
  color: #94a3b8;
  font-size: 10px;
}
.sr-only {
  position: absolute;
  width: 1px;
  height: 1px;
  overflow: hidden;
  clip: rect(0, 0, 0, 0);
}
@keyframes pulse {
  50% {
    opacity: 0.35;
  }
}
@media (prefers-reduced-motion: reduce) {
  .status-dot,
  .generating span {
    animation: none;
  }
}
@media (max-width: 700px) {
  .AiChatView {
    height: calc(100dvh - 104px);
    border-radius: 10px;
  }
  .chat-header {
    padding: 16px;
  }
  .header-title p {
    display: none;
  }
  .conversation {
    padding: 18px 12px;
  }
  .suggestions {
    grid-template-columns: 1fr;
  }
  .welcome {
    padding: 20px 0;
  }
  .welcome h2 {
    font-size: 20px;
  }
  .composer-area {
    padding: 12px;
  }
  .composer-actions span {
    font-size: 10px;
  }
}
</style>
