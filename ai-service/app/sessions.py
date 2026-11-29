"""限制内存会话数量和寿命，同一会话同一时间只执行一个请求。"""

import time
from dataclasses import dataclass

from fastapi import HTTPException
from langgraph.checkpoint.memory import InMemorySaver


@dataclass
class Session:
    last_used: float
    busy: bool = False


class SessionRegistry:
    def __init__(self, memory: InMemorySaver, ttl: int, limit: int) -> None:
        self.memory = memory
        self.ttl = ttl
        self.limit = limit
        self.entries: dict[str, Session] = {}

    async def acquire(self, thread_id: str) -> Session:
        """同步标记占用后才执行 await，避免同一线程并发修改 Checkpoint。"""
        existing = self.entries.get(thread_id)
        if existing and existing.busy:
            raise HTTPException(409, "该会话正在生成，请等待完成或停止生成")
        if not existing and len(self.entries) >= self.limit:
            raise HTTPException(429, "当前会话数已达上限，请稍后重试")
        session = existing or Session(time.monotonic())
        expired = not session.busy and time.monotonic() - session.last_used > self.ttl
        session.busy = True
        self.entries[thread_id] = session
        if expired:
            await self.memory.adelete_thread(thread_id)
        return session

    def release(self, session: Session) -> None:
        """流结束、失败和客户端取消都释放会话。"""
        session.busy = False
        session.last_used = time.monotonic()

    async def delete(self, thread_id: str) -> None:
        """清空用户主动结束的会话。"""
        session = self.entries.get(thread_id)
        if session and session.busy:
            raise HTTPException(409, "请先停止当前生成，再清空会话")
        self.entries.pop(thread_id, None)
        await self.memory.adelete_thread(thread_id)

    async def sweep(self) -> None:
        """同时清理消息 Checkpoint，避免只裁剪模型上下文却仍累积内存。"""
        expired = [
            key
            for key, session in self.entries.items()
            if not session.busy and time.monotonic() - session.last_used > self.ttl
        ]
        for thread_id in expired:
            await self.delete(thread_id)
