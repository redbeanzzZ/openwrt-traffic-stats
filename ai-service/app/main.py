"""FastAPI 生命周期入口。只启动一个 worker，使内存 Checkpointer 保持一致。"""

import asyncio
from contextlib import asynccontextmanager, suppress

from fastapi import FastAPI
from langgraph.checkpoint.memory import InMemorySaver

from app.agent.graph import create_graph
from app.api.chat import router
from app.config import settings
from app.node_client import NodeClient
from app.sessions import SessionRegistry


@asynccontextmanager
async def lifespan(app: FastAPI):
    """共享客户端、图和会话清理任务，不在每次聊天时重建模型。"""
    client = NodeClient(settings.node_api_base_url)
    memory = InMemorySaver()
    sessions = SessionRegistry(
        memory, settings.ai_session_ttl_sec, settings.ai_max_sessions
    )
    app.state.settings = settings
    app.state.sessions = sessions
    app.state.graph = (
        create_graph(settings, client, memory) if settings.model_configured else None
    )

    async def clean_sessions():
        """后台回收过期会话。"""
        while True:
            await asyncio.sleep(60)
            await sessions.sweep()

    cleaner = asyncio.create_task(clean_sessions())
    try:
        yield
    finally:
        cleaner.cancel()
        with suppress(asyncio.CancelledError):
            await cleaner
        await client.close()


app = FastAPI(title="OpenWrt AI 流量诊断", lifespan=lifespan)
app.include_router(router)
