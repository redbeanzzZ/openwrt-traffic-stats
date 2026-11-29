"""三个互补的查询工具：设备排名、协议分布和历史/WAN 验证。"""

from datetime import datetime, timedelta
from typing import Literal
from zoneinfo import ZoneInfo

from langchain_core.runnables import RunnableConfig
from langchain_core.tools import tool

from app.config import Settings
from app.node_client import NodeClient, ToolQueryError
from app.schemas import ComparisonCard, ProtocolCard, RankingCard

TIMEZONE = ZoneInfo("Asia/Shanghai")


def parse_time(value: str) -> datetime:
    """接受 ISO 8601 或 MySQL 时间，统一转为北京时间。"""
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        raise ToolQueryError(
            "时间格式错误，请使用 ISO 8601 或 YYYY-MM-DD HH:mm:ss"
        ) from None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=TIMEZONE)
    return parsed.astimezone(TIMEZONE)


def query_window(from_time: str | None, to_time: str | None) -> dict[str, str]:
    """未指定窗口时使用最近一小时，拒绝半个窗口或超大范围。"""
    if bool(from_time) != bool(to_time):
        raise ToolQueryError("from_time 和 to_time 必须同时提供")
    end = parse_time(to_time) if to_time else datetime.now(TIMEZONE)
    start = parse_time(from_time) if from_time else end - timedelta(hours=1)
    if not timedelta(0) < end - start <= timedelta(days=31):
        raise ToolQueryError("时间窗口必须大于零且不超过 31 天")
    return {
        "from": start.strftime("%Y-%m-%d %H:%M:%S"),
        "to": end.strftime("%Y-%m-%d %H:%M:%S"),
    }


def summarize_series(series: dict) -> dict:
    """图表保留完整点集，模型只接收汇总和峰值证据，避免时间序列挤占上下文。"""
    points = series["points"]
    return {
        **{key: value for key, value in series.items() if key != "points"},
        "bucket_count": len(points),
        "top_rx_buckets": sorted(
            points, key=lambda point: point["rx_bytes"], reverse=True
        )[:3],
        "top_tx_buckets": sorted(
            points, key=lambda point: point["tx_bytes"], reverse=True
        )[:3],
    }


def build_tools(client: NodeClient, settings: Settings) -> list:
    """共享 HTTP 连接池，工具定义中不保存用户会话数据。"""

    @tool
    async def get_top_traffic_devices(
        from_time: str | None = None,
        to_time: str | None = None,
        metric: Literal["total", "rx", "tx"] = "total",
        limit: int = 5,
    ) -> dict:
        """查设备流量排名。默认最近一小时前五名；rx=下载、tx=上传、total=总量。
        指定时间时同时传 from_time/to_time。返回 MAC/IP、字节量及占全体设备流量的比例。
        排名高不能直接证明带宽饱和；要进一步查协议和诊断上下文。
        """
        window = query_window(from_time, to_time)
        if not 1 <= limit <= 10:
            raise ToolQueryError("排名数量必须为 1~10")
        data = await client.query(
            "top-devices", {**window, "metric": metric, "limit": limit}
        )
        card = RankingCard(
            title="设备流量排名", window=window, metric=metric, items=data["devices"]
        )
        return {"data": data, "cards": [card.model_dump(by_alias=True)]}

    @tool
    async def get_device_protocol_detail(
        config: RunnableConfig,
        device: str | None = None,
        from_time: str | None = None,
        to_time: str | None = None,
    ) -> dict:
        """查指定 MAC/当前 IP 的协议分布与上传/下载占比。推荐使用排名结果中的 MAC。
        device 不填则使用上下文里最近明确查询的设备，时间不填则沿用上次窗口。
        IP 只表示当前映射，历史查询应使用 MAC。协议分类不等于精确 App 识别。
        """
        context = config["configurable"].get("analysis_context", {})
        identifier = device or context.get("last_mac")
        if not identifier:
            raise ToolQueryError("尚未明确目标设备，请先查询排名或向用户确认设备")
        window = (
            query_window(from_time, to_time)
            if from_time or to_time
            else context.get("last_window") or query_window(None, None)
        )
        data = await client.query("protocols", {**window, "device": identifier})
        card = ProtocolCard(
            title="设备协议分布",
            window=window,
            device=data["device"],
            items=data["protocols"],
        )
        return {"data": data, "cards": [card.model_dump(by_alias=True)]}

    @tool
    async def get_traffic_diagnosis_context(
        config: RunnableConfig,
        device: str | None = None,
        from_time: str | None = None,
        to_time: str | None = None,
        compare_days_ago: int = 1,
    ) -> dict:
        """查设备或 WAN 趋势、相同时间段历史流量和采集覆盖率，验证是否异常。
        device 可传 MAC/IP；留空查 WAN。时间留空沿用上次窗口；compare_days_ago 默认昨日。
        追问“它”必须传上下文 MAC。返回的 Mbps 为窗口平均值，不能代表瞬时峰值。
        """
        if not 1 <= compare_days_ago <= 30:
            raise ToolQueryError("历史对比天数必须为 1~30")
        context = config["configurable"].get("analysis_context", {})
        window = (
            query_window(from_time, to_time)
            if from_time or to_time
            else context.get("last_window") or query_window(None, None)
        )
        previous = {
            key: (parse_time(value) - timedelta(days=compare_days_ago)).strftime(
                "%Y-%m-%d %H:%M:%S"
            )
            for key, value in window.items()
        }
        params = {
            **window,
            "previous_from": previous["from"],
            "previous_to": previous["to"],
        }
        if device:
            params["device"] = device
        data = await client.query("context", params)
        data["capacity"] = {
            "upload_mbps": settings.wan_upload_mbps,
            "download_mbps": settings.wan_download_mbps,
        }
        card = ComparisonCard(
            title="流量与历史同时段对比",
            window=window,
            previous_window=data["previous_window"],
            device=data["device"],
            granularity=data["granularity"],
            current=data["current"]["points"],
            previous=data["previous"]["points"],
            current_coverage=data["coverage"]["current"],
            previous_coverage=data["coverage"]["previous"],
            rx_growth_percent=data["growth"]["rx_percent"],
            tx_growth_percent=data["growth"]["tx_percent"],
        )
        model_data = {
            **data,
            **{
                key: summarize_series(data[key])
                for key in ("current", "previous", "wan")
            },
        }
        return {
            "data": data,
            "model_data": model_data,
            "cards": [card.model_dump(by_alias=True)],
        }

    return [
        get_top_traffic_devices,
        get_device_protocol_detail,
        get_traffic_diagnosis_context,
    ]
