import { computed, ref } from 'vue';
import { defineStore } from 'pinia';
import { deleteChatThread, streamChat } from '../api/ai';
import type { ChatEvent, ChatMessage } from '../types/ai';

/**
 * @description: 使用 getRandomValues 生成 UUID，兼容局域网 HTTP 页面
 */
function createId(): string {
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  bytes[6] = (bytes[6] & 0x0f) | 0x40;
  bytes[8] = (bytes[8] & 0x3f) | 0x80;
  const HEX = Array.from(bytes, (value) => value.toString(16).padStart(2, '0')).join('');
  return `${HEX.slice(0, 8)}-${HEX.slice(8, 12)}-${HEX.slice(12, 16)}-${HEX.slice(16, 20)}-${HEX.slice(20)}`;
}

export const useAiChatStore = defineStore('ai-chat', () => {
  // 页面切换时保留当前会话；浏览器刷新后建立新的内存会话。
  const threadId = ref(createId());
  const messages = ref<ChatMessage[]>([]);
  const error = ref('');
  const busy = ref(false);
  const generating = ref(false);
  const hasMessages = computed(() => messages.value.length > 0);
  let controller: AbortController | null = null;

  /**
   * @description: 按事件类型更新对应助手消息，不重新创建图表卡片
   */
  function applyEvent(message: ChatMessage, event: ChatEvent): void {
    switch (event.event) {
      case 'message':
        message.text = `${message.text}${event.data.delta}`;
        break;
      case 'status': {
        const INDEX = message.tools.findIndex((tool) => tool.call_id === event.data.call_id);
        if (INDEX < 0) message.tools.push(event.data);
        else message.tools[INDEX] = event.data;
        break;
      }
      case 'card':
        if (!message.cards.some((card) => card.card_id === event.data.card_id))
          message.cards.push(event.data);
        break;
      case 'error':
        message.state = 'failed';
        message.error = event.data.message;
        break;
      case 'done':
        message.state = event.data.reason === 'completed' ? 'completed' : 'failed';
        break;
    }
  }

  /**
   * @description: 发起一轮对话，所有结束路径均恢复输入状态
   */
  async function send(prompt: string): Promise<void> {
    if (busy.value || !prompt.trim()) return;
    busy.value = true;
    generating.value = true;
    error.value = '';
    controller = new AbortController();
    messages.value.push({
      id: createId(),
      role: 'user',
      text: prompt.trim(),
      tools: [],
      cards: [],
      state: 'completed',
    });
    messages.value.push({
      id: createId(),
      role: 'assistant',
      text: '',
      tools: [],
      cards: [],
      state: 'streaming',
    });
    const message = messages.value[messages.value.length - 1];
    try {
      await streamChat(prompt.trim(), threadId.value, controller.signal, (event) =>
        applyEvent(message, event)
      );
    } catch (cause) {
      const CANCELLED = controller.signal.aborted;
      message.state = CANCELLED ? 'cancelled' : 'failed';
      if (!CANCELLED)
        message.error = cause instanceof Error ? cause.message : '对话失败，请稍后重试';
    } finally {
      for (const tool of message.tools) {
        if (tool.state === 'running')
          tool.state = message.state === 'cancelled' ? 'cancelled' : 'failed';
      }
      controller = null;
      busy.value = false;
      generating.value = false;
    }
  }

  /**
   * @description: 终止浏览器流连接，服务端随断开取消 Agent 执行
   */
  function stop(): void {
    controller?.abort();
  }

  /**
   * @description: 服务端记忆清理成功后再重置本地会话
   */
  async function newThread(): Promise<void> {
    if (busy.value) return;
    busy.value = true;
    error.value = '';
    try {
      await deleteChatThread(threadId.value);
      threadId.value = createId();
      messages.value = [];
    } catch (cause) {
      error.value = cause instanceof Error ? cause.message : '新建会话失败';
    } finally {
      busy.value = false;
    }
  }

  return { messages, error, busy, generating, hasMessages, send, stop, newThread };
});
