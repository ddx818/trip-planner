"""旅行规划图状态定义 — 纯业务数据, 全部可序列化 (支持 checkpoint 持久化)"""
from typing import TypedDict, Annotated, Optional
from operator import add

from ..models.schemas import TripRequest, TripPlan


class TripState(TypedDict):
    """旅行规划图的共享状态 (LangGraph StateGraph 的 State)

    model 和 tools 已从 State 移除, 通过 RunnableConfig.configurable 传递。
    这使得所有状态字段可序列化, 解锁了 checkpointer / interrupt / get_state 等能力。
    """

    # ── 输入 ──
    request: TripRequest          # 用户原始请求 (Pydantic 模型)

    # ── 并行搜索产出 ──
    attractions_result: str       # search_attractions ReAct Agent 最终回复文本
    weather_result: str           # query_weather ReAct Agent 最终回复文本

    # ── 分天规划 ──
    daily_plans: list[dict]       # LLM 直接输出的 JSON 数组, 每个 dict 格式:
                                  # {date, day_index, attractions: [{name, address, location}]}

    # ── 审查 ──
    review_result: str            # "PASS" 或 "REVISE: <具体修改建议>"
    review_round: int             # 审查轮次计数器, 初始 0
    review_log: Annotated[list[str], add]  # 审查追溯日志 (reducer: 自动追加)

    # ── 记忆召回 (分流注入, 由 recall 节点产出) ──
    recalled_plan_context: str    # → daily_planner, 含审查教训 + 已去景点列表
    recalled_hotel_context: str   # → hotel_food, 含酒店/餐饮评分分层数据

    # ── 酒店餐饮 ──
    hotel_food_result: str        # 美团 mttravel CLI 返回的结构化文本

    # ── 最终输出 ──
    trip_plan: Optional[TripPlan] # Pydantic 模型, final_planner 产出, 初始为 None
    error: str                    # 全局错误信息
