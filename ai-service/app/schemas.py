"""SSE 卡片的服务端契约：所有数值来自查询工具，不由模型生成。"""

from typing import Annotated, Literal
from uuid import UUID, uuid4

from pydantic import BaseModel, Field, TypeAdapter


class ChatRequest(BaseModel):
    prompt: str = Field(min_length=1, max_length=4000)
    thread_id: UUID


class TimeWindow(BaseModel):
    from_: str = Field(alias="from")
    to: str


class DeviceIdentity(BaseModel):
    mac: str
    hostname: str | None
    ip: str | None


class TrafficPoint(BaseModel):
    ts: str
    rx_bytes: float = Field(ge=0)
    tx_bytes: float = Field(ge=0)


class CardBase(BaseModel):
    schema_version: Literal[1] = 1
    card_id: str = Field(default_factory=lambda: str(uuid4()))
    source_tool_call_id: str = ""
    title: str
    window: TimeWindow


class RankedDevice(DeviceIdentity):
    rx_bytes: float = Field(ge=0)
    tx_bytes: float = Field(ge=0)
    share_percent: float = Field(ge=0, le=100.000001)


class RankingCard(CardBase):
    type: Literal["device_ranking"] = "device_ranking"
    metric: Literal["total", "rx", "tx"]
    items: list[RankedDevice]


class ProtocolItem(BaseModel):
    layer7: str
    rx_bytes: float = Field(ge=0)
    tx_bytes: float = Field(ge=0)


class ProtocolCard(CardBase):
    type: Literal["protocol_distribution"] = "protocol_distribution"
    device: DeviceIdentity
    items: list[ProtocolItem]


class Coverage(BaseModel):
    successful_samples: int
    expected_samples: int
    sufficient: bool


class ComparisonCard(CardBase):
    type: Literal["traffic_comparison"] = "traffic_comparison"
    device: DeviceIdentity | None
    previous_window: TimeWindow
    granularity: Literal["minute", "hour", "day"]
    current: list[TrafficPoint]
    previous: list[TrafficPoint]
    current_coverage: Coverage
    previous_coverage: Coverage
    rx_growth_percent: float | None
    tx_growth_percent: float | None


TrafficCard = Annotated[
    RankingCard | ProtocolCard | ComparisonCard, Field(discriminator="type")
]
CARD_ADAPTER = TypeAdapter(TrafficCard)
