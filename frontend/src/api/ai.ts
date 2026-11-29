import type { ChatEvent } from '../types/ai';

/**
 * @description: 读取失败响应中的 FastAPI 错误，不将 HTML 代理错误展示给用户
 */
async function responseError(response: Response): Promise<Error> {
  let message = `AI 服务请求失败（HTTP ${response.status}），请确认服务已启动`;
  try {
    const body = await response.json();
    if (typeof body.detail === 'string') message = body.detail;
  } catch {
    // Vite/Nginx 在上游不可达时不保证返回 JSON。
  }
  return new Error(message);
}

/**
 * @description: 解析一个完整 SSE 帧，心跳和未知事件不产生消息
 */
export function parseChatFrame(frame: string): ChatEvent | null {
  let event = '';
  const lines: string[] = [];
  for (const LINE of frame.split('\n')) {
    if (LINE.startsWith('event:')) event = LINE.slice(6).trim();
    if (LINE.startsWith('data:')) lines.push(LINE.slice(5).replace(/^ /, ''));
  }
  let result: ChatEvent | null = null;
  if (['status', 'message', 'card', 'error', 'done'].includes(event) && lines.length) {
    const data = JSON.parse(lines.join('\n'));
    if (
      event === 'card' &&
      (data.schema_version !== 1 ||
        !['device_ranking', 'protocol_distribution', 'traffic_comparison'].includes(data.type))
    ) {
      throw new Error('AI 图表数据版本不受支持，请刷新页面');
    }
    result = { event, data } as ChatEvent;
  }
  return result;
}

/**
 * @description: 使用 POST Fetch 读取 SSE，处理 UTF-8 分块、CRLF 和意外断流
 */
export async function streamChat(
  prompt: string,
  threadId: string,
  signal: AbortSignal,
  onEvent: (event: ChatEvent) => void
): Promise<void> {
  const response = await fetch('/api/ai/chat/stream', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', Accept: 'text/event-stream' },
    body: JSON.stringify({ prompt, thread_id: threadId }),
    signal,
  });
  if (!response.ok) throw await responseError(response);
  if (!response.body || !response.headers.get('content-type')?.includes('text/event-stream')) {
    throw new Error('AI 服务未返回事件流，请检查代理配置');
  }
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = '';
  let completed = false;
  try {
    while (true) {
      const { done, value } = await reader.read();
      buffer = `${buffer}${decoder.decode(value, { stream: !done })}`;
      // 正则直接匹配分隔符，允许 CR 与 LF 分别到达不同网络分块。
      let separator = /\r?\n\r?\n/.exec(buffer);
      while (separator) {
        const frame = buffer.slice(0, separator.index).replace(/\r\n/g, '\n');
        buffer = buffer.slice(separator.index + separator[0].length);
        const event = parseChatFrame(frame);
        if (event) {
          completed = event.event === 'done' || completed;
          onEvent(event);
        }
        separator = /\r?\n\r?\n/.exec(buffer);
      }
      if (done || completed) break;
    }
    if (!completed) throw new Error('连接提前中断，回答可能不完整，请重试');
  } finally {
    await reader.cancel().catch(() => undefined);
    reader.releaseLock();
  }
}

/**
 * @description: 新建会话前清理服务端旧记忆
 */
export async function deleteChatThread(threadId: string): Promise<void> {
  const response = await fetch(`/api/ai/threads/${threadId}`, { method: 'DELETE' });
  if (!response.ok) throw await responseError(response);
}
