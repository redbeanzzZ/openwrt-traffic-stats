"""显式 ReAct 条件边：模型决定调用工具，工具结果回到模型，直到给出回答。"""

import json
from datetime import datetime
from typing import Annotated, TypedDict

from langchain_anthropic import ChatAnthropic
from langchain_core.messages import (
    AIMessage,
    BaseMessage,
    RemoveMessage,
    SystemMessage,
    ToolMessage,
    trim_messages,
)
from langchain_core.messages.utils import count_tokens_approximately
from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.config import get_stream_writer
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages

from app.agent.prompts import SYSTEM_PROMPT
from app.agent.tools import TIMEZONE, build_tools
from app.config import Settings
from app.node_client import NodeClient, ToolQueryError
from app.schemas import CARD_ADAPTER


class AgentState(TypedDict, total=False):
    messages: Annotated[list[BaseMessage], add_messages]
    last_mac: str | None
    last_window: dict | None
    tool_rounds: int


TOOL_LABELS = {
    "get_top_traffic_devices": "查询设备流量排名",
    "get_device_protocol_detail": "查询设备协议分布",
    "get_traffic_diagnosis_context": "查询趋势、历史对比与采集状态",
}


def create_graph(settings: Settings, client: NodeClient, memory: InMemorySaver):
    """构建单进程共享图；会话状态由 thread_id 隔离。"""
    model = ChatAnthropic(
        model=settings.anthropic_model,
        api_key=settings.anthropic_api_key,
        base_url=settings.anthropic_base_url,
        max_tokens=4096,
        timeout=60,
        max_retries=1,
        streaming=True,
    )
    tools = build_tools(client, settings)
    tools_by_name = {item.name: item for item in tools}
    tool_model = model.bind_tools(tools)

    async def chatbot(state: AgentState):
        """裁剪完整消息对，并把设备/时间实体独立注入提示词。"""
        messages = trim_messages(
            state["messages"],
            max_tokens=10000,
            token_counter=count_tokens_approximately,
            strategy="last",
            start_on="human",
            end_on=("human", "tool"),
            allow_partial=False,
        )
        prompt = SYSTEM_PROMPT.format(
            now=datetime.now(TIMEZONE).isoformat(timespec="seconds"),
            last_mac=state.get("last_mac") or "未确定",
            last_window=json.dumps(state.get("last_window"), ensure_ascii=False),
        )
        selected_model = (
            tool_model
            if state.get("tool_rounds", 0) < settings.ai_max_tool_rounds
            else model
        )
        if selected_model is model:
            prompt = (
                f"{prompt}\n工具调查轮数已到上限，根据现有证据作答并说明未确认部分。"
            )
        answer = await selected_model.ainvoke([SystemMessage(prompt), *messages])
        retained_ids = {message.id for message in messages}
        removals = [
            RemoveMessage(id=message.id)
            for message in state["messages"]
            if message.id and message.id not in retained_ids
        ]
        return {"messages": [*removals, answer]}

    async def execute_tools(state: AgentState, config: RunnableConfig):
        """发送真实执行事件，校验卡片，并回传 ToolMessage 完成闭环。"""
        writer = get_stream_writer()
        results = []
        last_mac = state.get("last_mac")
        last_window = state.get("last_window")
        message = state["messages"][-1]
        assert isinstance(message, AIMessage)
        for call in message.tool_calls:
            name = call["name"]
            call_id = call["id"]
            label = TOOL_LABELS.get(name, name)
            writer(
                {
                    "event": "status",
                    "data": {
                        "call_id": call_id,
                        "tool": name,
                        "label": label,
                        "state": "running",
                    },
                }
            )
            try:
                if name not in tools_by_name:
                    raise ToolQueryError("不支持的工具，请选择已注册的查询工具")
                tool_config = {
                    **config,
                    "configurable": {
                        **config.get("configurable", {}),
                        "analysis_context": {
                            "last_mac": last_mac,
                            "last_window": last_window,
                        },
                    },
                }
                result = await tools_by_name[name].ainvoke(
                    call["args"], config=tool_config
                )
                data = result["data"]
                for raw_card in result["cards"]:
                    card = CARD_ADAPTER.validate_python(
                        {**raw_card, "source_tool_call_id": call_id}
                    )
                    writer({"event": "card", "data": card.model_dump(by_alias=True)})
                last_window = data["window"]
                if data.get("device"):
                    last_mac = data["device"]["mac"]
                elif data.get("devices"):
                    last_mac = data["devices"][0]["mac"]
                results.append(
                    ToolMessage(
                        content=json.dumps(
                            result.get("model_data", data), ensure_ascii=False
                        ),
                        tool_call_id=call_id,
                        name=name,
                    )
                )
                writer(
                    {
                        "event": "status",
                        "data": {
                            "call_id": call_id,
                            "tool": name,
                            "label": label,
                            "state": "completed",
                        },
                    }
                )
            except (ToolQueryError, ValueError) as error:
                # 校验错误不回传可能含敏感配置的异常详情。
                detail = (
                    str(error)
                    if isinstance(error, ToolQueryError)
                    else "工具参数或返回数据不符合契约，请调整查询"
                )
                results.append(
                    ToolMessage(
                        content=json.dumps({"error": detail}, ensure_ascii=False),
                        tool_call_id=call_id,
                        name=name,
                        status="error",
                    )
                )
                writer(
                    {
                        "event": "status",
                        "data": {
                            "call_id": call_id,
                            "tool": name,
                            "label": label,
                            "state": "failed",
                            "detail": detail,
                        },
                    }
                )
        return {
            "messages": results,
            "last_mac": last_mac,
            "last_window": last_window,
            "tool_rounds": state.get("tool_rounds", 0) + 1,
        }

    def route(state: AgentState):
        """工具请求存在时走回环，否则结束本轮。"""
        message = state["messages"][-1]
        return "tools" if isinstance(message, AIMessage) and message.tool_calls else END

    builder = StateGraph(AgentState)
    builder.add_node("chatbot", chatbot)
    builder.add_node("tools", execute_tools)
    builder.add_edge(START, "chatbot")
    builder.add_conditional_edges("chatbot", route, {"tools": "tools", END: END})
    builder.add_edge("tools", "chatbot")
    return builder.compile(checkpointer=memory)
