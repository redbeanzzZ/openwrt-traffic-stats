"""POST SSE 接口：只转发公开正文与真实工具事件。"""

import asyncio
import json
import logging
from contextlib import suppress
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from app.schemas import ChatRequest

router = APIRouter(prefix="/api/ai")
logger = logging.getLogger(__name__)


def encode_event(event: str, data: dict) -> str:
    """每条事件独立 JSON 编码，正文换行不会破坏 SSE 帧边界。"""
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def visible_text(content: str | list) -> str:
    """Anthropic 流式块只提取 text，不输出 thinking 或 tool_use。"""
    if isinstance(content, str):
        return content
    return "".join(
        block.get("text", "")
        for block in content
        if isinstance(block, dict) and block.get("type") == "text"
    )


async def repaired_input(graph, config: dict, prompt: str) -> list:
    """取消发生在工具调用中时，补齐失败结果，保证下一轮消息符合 Claude 协议。"""
    snapshot = await graph.aget_state(config)
    messages = snapshot.values.get("messages", [])
    repair = []
    for index in range(len(messages) - 1, -1, -1):
        message = messages[index]
        if isinstance(message, AIMessage):
            answered = {
                item.tool_call_id
                for item in messages[index + 1 :]
                if isinstance(item, ToolMessage)
            }
            repair = [
                ToolMessage(
                    content="上次工具执行被中断，尚未取得结果。需要时重新查询。",
                    tool_call_id=call["id"],
                    name=call["name"],
                    status="error",
                )
                for call in message.tool_calls
                if call["id"] not in answered
            ]
            break
    return [*repair, HumanMessage(content=prompt)]


@router.get("/health")
async def health(request: Request):
    """不触发付费模型请求，也不暴露密钥。"""
    return {"status": "ok", "configured": request.app.state.graph is not None}


@router.delete("/threads/{thread_id}", status_code=204)
async def delete_thread(thread_id: UUID, request: Request):
    """前端新建会话时释放旧会话记忆。"""
    await request.app.state.sessions.delete(str(thread_id))


@router.post("/chat/stream")
async def chat(body: ChatRequest, request: Request):
    """先检查配置和会话占用，再开始 SSE，流内失败使用 error/done 事件。"""
    graph = request.app.state.graph
    if graph is None:
        raise HTTPException(
            503,
            "请在 AI 服务的 .env 中填写 ANTHROPIC_API_KEY 和 ANTHROPIC_MODEL，并重启 AI 服务",
        )
    prompt = body.prompt.strip()
    if not prompt:
        raise HTTPException(422, "请输入问题")
    sessions = request.app.state.sessions
    session = await sessions.acquire(str(body.thread_id))
    settings = request.app.state.settings
    config = {
        "configurable": {"thread_id": str(body.thread_id)},
        "recursion_limit": settings.ai_max_tool_rounds * 2 + 4,
    }

    async def stream():
        """有界队列提供背压，断开连接时取消图执行，15 秒心跳防止代理断流。"""
        queue: asyncio.Queue[str | None] = asyncio.Queue(maxsize=32)

        async def produce():
            reason = "completed"
            try:
                async with asyncio.timeout(settings.ai_request_timeout_sec):
                    messages = await repaired_input(graph, config, prompt)
                    previous_message_id = None
                    emitted_text = False
                    async for mode, payload in graph.astream(
                        {"messages": messages, "tool_rounds": 0},
                        config,
                        stream_mode=["messages", "custom"],
                    ):
                        if mode == "custom":
                            await queue.put(
                                encode_event(payload["event"], payload["data"])
                            )
                        elif mode == "messages":
                            chunk, metadata = payload
                            if metadata.get("langgraph_node") != "chatbot":
                                continue
                            text = visible_text(chunk.content)
                            if text:
                                if emitted_text and chunk.id != previous_message_id:
                                    text = f"\n\n{text}"
                                await queue.put(
                                    encode_event("message", {"delta": text})
                                )
                                previous_message_id = chunk.id
                                emitted_text = True
            except TimeoutError:
                reason = "error"
                await queue.put(
                    encode_event(
                        "error",
                        {
                            "code": "timeout",
                            "message": "分析超时，请缩小查询范围后重试",
                        },
                    )
                )
            # 流已开始，统一转换为 error 事件，避免未知异常直接截断响应。
            except Exception as error:  # noqa: BLE001
                reason = "error"
                status = getattr(error, "status_code", None)
                logger.warning(
                    "AI request failed: %s (status=%s)", type(error).__name__, status
                )
                detail = {
                    401: "模型认证失败，请检查 ANTHROPIC_API_KEY",
                    403: "模型访问被拒绝，请检查 Key 权限和模型权限",
                    404: "模型接口或模型不存在，请检查服务根地址与模型 ID",
                    429: "模型服务限流或额度不足，请稍后重试并检查账户额度",
                }.get(
                    status, "AI 分析失败，请检查模型地址、模型 ID、Key 及服务日志后重试"
                )
                await queue.put(
                    encode_event(
                        "error",
                        {
                            "code": "agent_error",
                            "message": detail,
                        },
                    )
                )
            await queue.put(
                encode_event("done", {"reason": reason, "message_id": str(uuid4())})
            )
            await queue.put(None)

        task = asyncio.create_task(produce())
        try:
            while True:
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=15)
                except TimeoutError:
                    yield ": heartbeat\n\n"
                    continue
                if event is None:
                    break
                yield event
        finally:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task
            sessions.release(session)

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no"},
    )
