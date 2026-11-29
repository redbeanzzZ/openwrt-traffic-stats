"""只允许查询固定的 Node 分析接口，不执行模型生成的 SQL 或 URL。"""

import httpx


class ToolQueryError(Exception):
    """可以安全地返回模型和前端的查询错误。"""


class NodeClient:
    def __init__(self, base_url: str) -> None:
        self.client = httpx.AsyncClient(base_url=base_url.rstrip("/"), timeout=20)

    async def query(self, endpoint: str, params: dict) -> dict:
        """调用固定路径，网络错误保留为失败，绝不伪造成空数据。"""
        try:
            response = await self.client.get(f"/api/analysis/{endpoint}", params=params)
            response.raise_for_status()
            return response.json()
        except httpx.HTTPStatusError as error:
            if error.response.status_code in (400, 404, 409):
                raise ToolQueryError(error.response.json()["error"]) from None
            raise ToolQueryError("Node 查询失败，请检查后端与数据库状态") from None
        except (httpx.RequestError, ValueError):
            raise ToolQueryError(
                "无法读取 Node 数据，请确认后端已启动且连接地址正确"
            ) from None

    async def close(self) -> None:
        """关闭连接池。"""
        await self.client.aclose()
