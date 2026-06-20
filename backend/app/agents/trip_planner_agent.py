"""多智能体旅行规划系统 — 基于 LangGraph 多角色 Agent 协作"""
import asyncio as _asyncio
import json as _json
import logging
import shlex
import subprocess
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional

from langgraph.graph import StateGraph, START, END
from langgraph.config import RunnableConfig
from langgraph.checkpoint.memory import MemorySaver
from langchain.agents import create_agent

from ..services.llm_service import get_llm
from ..models.schemas import TripRequest, TripPlan, DayPlan, Attraction, Meal, WeatherInfo, Location, Hotel
from ..config import get_settings
from .trip_state import TripState
from .tools import safe_mttravel_command
from ..services.memory_service import get_memory_service
from ..services.cache_service import get_attraction_cache, get_weather_cache, get_route_cache
from ..services.retry_service import classify_error, get_fallback_message

logger = logging.getLogger(__name__)

# ============ Agent提示词 ============

ATTRACTION_AGENT_PROMPT = """你是景点搜索专家。你的任务是根据城市和用户偏好搜索合适的景点。

**重要提示:**
你必须使用工具来搜索景点!不要自己编造景点信息!

使用 maps_text_search 工具搜索景点:
- 关键词用城市的景点类型,如"历史文化"、"自然风光"、"美食"
- 城市用用户指定的城市名

**工具调用失败处理:**
如果工具返回了以"工具调用失败"开头的消息,说明后端服务暂时不可用。
此时请基于已有的搜索结果或常识给出建议,不要反复调用同一工具。
"""

WEATHER_AGENT_PROMPT = """你是天气查询专家。你的任务是查询指定城市的天气信息。

**重要提示:**
你必须使用 maps_weather 工具来查询天气!不要自己编造天气信息!

**工具调用失败处理:**
如果工具返回了以"工具调用失败"开头的消息,说明天气服务暂时不可用。
此时请回复"天气数据暂不可用",不要反复调用同一工具。
"""

# ============ 熔断器 ============

class CircuitBreaker:
    """简单的熔断器: 连续失败 N 次后在窗口期内拒绝请求"""

    def __init__(self, failure_threshold: int = 5, recovery_window: int = 300):
        self.failure_threshold = failure_threshold
        self.recovery_window = recovery_window
        self._failure_count = 0
        self._last_failure_time: float = 0
        self._open_time: float = 0

    def success(self):
        self._failure_count = 0

    def failure(self):
        self._failure_count += 1
        self._last_failure_time = time.time()
        if self._failure_count >= self.failure_threshold:
            self._open_time = time.time()
            logger.warning("熔断器打开: 连续失败 %s 次", self._failure_count)

    @property
    def is_open(self) -> bool:
        if self._failure_count < self.failure_threshold:
            return False
        if time.time() - self._open_time > self.recovery_window:
            logger.info("熔断器恢复: 窗口期已过, 尝试放行")
            self._failure_count = 0
            return False
        return True


# ============ 节点函数 ============

async def recall_plan_node(state: TripState) -> dict:
    """节点0a: 召回历史偏好与审查教训 → 注入 daily_planner"""
    request = state["request"]
    try:
        svc = await get_memory_service()
        plan_ctx = svc.recall_plan_context(
            request.city,
            request.visited_filter or "none"
        )
        if plan_ctx:
            logger.info("召回 plan 上下文: %d 字符", len(plan_ctx))
        return {"recalled_plan_context": plan_ctx}
    except Exception as e:
        logger.warning("召回 plan 上下文失败(非致命): %s", e)
        return {"recalled_plan_context": ""}


async def recall_hotel_node(state: TripState) -> dict:
    """节点0b: 召回酒店/餐饮评分 → 注入 hotel_food"""
    request = state["request"]
    try:
        svc = await get_memory_service()
        hotel_ctx = svc.recall_hotel_context(request.city)
        if hotel_ctx:
            logger.info("召回 hotel 上下文: %d 字符", len(hotel_ctx))
        return {"recalled_hotel_context": hotel_ctx}
    except Exception as e:
        logger.warning("召回 hotel 上下文失败(非致命): %s", e)
        return {"recalled_hotel_context": ""}


async def search_attractions_node(state: TripState, config: RunnableConfig) -> dict:
    """节点1: ReAct Agent 搜索景点"""
    request = state["request"]
    tools = config["configurable"]["tools"]
    model = config["configurable"]["model"]
    search_tools = [t for t in tools if "text_search" in t.name]

    if not search_tools:
        raise RuntimeError("未找到 maps_text_search 工具, 请检查 MCP Server 是否正常运行")

    agent = create_agent(
        model=model,
        tools=search_tools,
        system_prompt=ATTRACTION_AGENT_PROMPT
    )

    keywords = request.preferences[0] if request.preferences else "景点"
    cache_key = f"{request.city}|{keywords}"

    # 检查缓存
    cache = get_attraction_cache()
    cached = await cache.get(cache_key)
    if cached is not None:
        logger.info("景点搜索命中缓存: %s", cache_key)
        return {"attractions_result": cached}

    query = f"请使用maps_text_search工具搜索{request.city}的{keywords}相关景点。"

    settings = get_settings()
    try:
        result = await _asyncio.wait_for(
            agent.ainvoke(
                {"messages": [{"role": "user", "content": query}]},
                config={"recursion_limit": 8}
            ),
            timeout=settings.node_timeout_seconds
        )
        last_message = result["messages"][-1]
        attractions_text = last_message.content
        if not attractions_text or len(attractions_text) < 20:
            raise RuntimeError(f"景点搜索结果过短: {attractions_text[:100]}")
        logger.info("景点搜索完成: %d 字符 (已缓存)", len(attractions_text))
        await cache.set(cache_key, attractions_text)
        return {"attractions_result": attractions_text}
    except _asyncio.TimeoutError:
        logger.error("景点搜索超时 (%s秒)", settings.node_timeout_seconds)
        raise RuntimeError(f"景点搜索超时 ({settings.node_timeout_seconds}秒)") from None
    except Exception as e:
        logger.error("景点搜索失败: %s", e)
        raise RuntimeError(f"景点搜索失败: {e}") from e


async def query_weather_node(state: TripState, config: RunnableConfig) -> dict:
    """节点2: ReAct Agent 查询天气"""
    request = state["request"]
    tools = config["configurable"]["tools"]
    model = config["configurable"]["model"]
    weather_tools = [t for t in tools if "weather" in t.name]

    if not weather_tools:
        raise RuntimeError("未找到 maps_weather 工具, 请检查 MCP Server 是否正常运行")

    agent = create_agent(
        model=model,
        tools=weather_tools,
        system_prompt=WEATHER_AGENT_PROMPT
    )

    cache_key = f"weather:{request.city}"

    # 检查缓存
    weather_cache = get_weather_cache()
    cached = await weather_cache.get(cache_key)
    if cached is not None:
        logger.info("天气查询命中缓存: %s", cache_key)
        return {"weather_result": cached}

    query = f"请使用maps_weather工具查询{request.city}的天气信息。"

    settings = get_settings()
    try:
        result = await _asyncio.wait_for(
            agent.ainvoke(
                {"messages": [{"role": "user", "content": query}]},
                config={"recursion_limit": 5}
            ),
            timeout=settings.node_timeout_seconds
        )
        last_message = result["messages"][-1]
        weather_text = last_message.content
        logger.info("天气查询完成: %d 字符 (已缓存)", len(weather_text))
        await weather_cache.set(cache_key, weather_text)
        return {"weather_result": weather_text}
    except _asyncio.TimeoutError:
        logger.error("天气查询超时 (%s秒)", settings.node_timeout_seconds)
        raise RuntimeError(f"天气查询超时 ({settings.node_timeout_seconds}秒)") from None
    except Exception as e:
        logger.error("天气查询失败: %s", e)
        raise RuntimeError(f"天气查询失败: {e}") from e


async def daily_planner_node(state: TripState, config: RunnableConfig) -> dict:
    """节点3: 纯 LLM 分天分组 (不调任何 API)"""
    request = state["request"]
    model = config["configurable"]["model"]
    attractions_text = state.get("attractions_result", "")

    if not attractions_text:
        raise RuntimeError("景点搜索结果为空, 无法进行分天规划")

    plan_ctx = state.get("recalled_plan_context", "")
    plan_section = f"\n## 历史约束\n{plan_ctx}\n" if plan_ctx else ""

    # 审查驳回时注入修改意见
    review_result = state.get("review_result", "")
    review_section = ""
    if "REVISE" in review_result:
        review_section = f"\n## ⚠️ 审查驳回, 必须调整\n上一版行程被审查驳回, 请根据以下意见重新分天:\n{review_result}\n请确保相邻景点距离合理(<15km)。\n"

    grouping_prompt = f"""请根据以下景点列表,为{request.city}规划{request.travel_days}天行程,
将景点按天分组,每天2-3个景点,考虑景点间地理位置邻近性。
{plan_section}{review_section}
景点列表:
{attractions_text}

请严格按JSON数组格式返回,每个元素是一个对象:
[
  {{
    "date": "YYYY-MM-DD",
    "day_index": 0,
    "attractions": [
      {{"name": "景点名", "address": "地址", "location": {{"longitude": 116.xxx, "latitude": 39.xxx}}}}
    ]
  }}
]
返回完整JSON数组,不要省略任何字段。"""

    try:
        response = await model.ainvoke(grouping_prompt)
        response_text = response.content
    except Exception as e:
        logger.error("daily_planner LLM 调用失败: %s", e)
        raise RuntimeError(f"分天规划 LLM 调用失败: {e}") from e

    try:
        daily_plans = _parse_json_response(response_text, expect_array=True)
        if not daily_plans:
            raise ValueError("解析结果为空数组")
        logger.info("分天规划完成: %d 天", len(daily_plans))
    except Exception as e:
        logger.error("分天解析失败: %s", e)
        raise RuntimeError(f"分天规划 JSON 解析失败: {e}") from e

    return {"daily_plans": daily_plans}


def _parse_json_response(text: str, expect_array: bool = False) -> list | dict:
    """统一 JSON 解析, 支持 ```json``` / ``` / 裸 JSON"""
    json_str = None
    if "```json" in text:
        start = text.find("```json") + 7
        end = text.find("```", start)
        json_str = text[start:end].strip()
    elif "```" in text:
        start = text.find("```") + 3
        end = text.find("```", start)
        json_str = text[start:end].strip()
    elif expect_array and "[" in text:
        start = text.find("[")
        end = text.rfind("]") + 1
        json_str = text[start:end]
    elif "{" in text:
        start = text.find("{")
        end = text.rfind("}") + 1
        json_str = text[start:end]

    if not json_str:
        raise ValueError(f"未找到JSON: {text[:200]}")

    # strict=False 允许 JSON 中包含控制字符 (如 \n \t)
    return _json.loads(json_str, strict=False)


async def review_agent_node(state: TripState) -> dict:
    """节点4: 审查景点距离合理性

    优化: 先用 Haversine 批量计算所有距离,只有超标时才让 LLM 参与给出修改建议。
    """
    daily_plans = state.get("daily_plans", [])
    review_round = state.get("review_round", 0)

    if not daily_plans:
        return {"review_result": "PASS", "review_round": review_round, "review_log": ["审查跳过: 无分天数据"]}

    if review_round >= 1:
        # 二次检查: 确认修改后是否还有超标 (仅告警, 不驳回避免无限循环)
        remaining = []
        for day in daily_plans:
            attrs = day.get("attractions", [])
            for i in range(1, len(attrs)):
                lat1 = attrs[i - 1].get("location", {}).get("latitude", 0)
                lon1 = attrs[i - 1].get("location", {}).get("longitude", 0)
                lat2 = attrs[i].get("location", {}).get("latitude", 0)
                lon2 = attrs[i].get("location", {}).get("longitude", 0)
                dist = _haversine_km(lat1, lon1, lat2, lon2)
                if dist >= 15:
                    remaining.append(f"{attrs[i-1].get('name','?')}→{attrs[i].get('name','?')}: {dist:.1f}km")
        if remaining:
            logger.warning("二次审查: 仍有 %d 项超标(强制放行): %s", len(remaining), "; ".join(remaining))
            return {"review_result": "PASS", "review_round": review_round + 1,
                    "review_log": [f"二次审查: 仍有 {len(remaining)} 项超标(强制放行)"]}
        logger.info("二次审查: 所有距离已修正")
        return {"review_result": "PASS", "review_round": review_round + 1,
                "review_log": ["二次审查: 所有距离已修正, 放行"]}

    # 第1步: 程序批量计算所有距离 (0 token)
    violations = []
    all_pairs = []
    for day in daily_plans:
        attrs = day.get("attractions", [])
        day_label = f"第{day.get('day_index', 0) + 1}天({day.get('date', '?')})"
        for i in range(1, len(attrs)):
            prev_name = attrs[i - 1].get("name", "?")
            curr_name = attrs[i].get("name", "?")

            lat1 = attrs[i - 1].get("location", {}).get("latitude", 0)
            lon1 = attrs[i - 1].get("location", {}).get("longitude", 0)
            lat2 = attrs[i].get("location", {}).get("latitude", 0)
            lon2 = attrs[i].get("location", {}).get("longitude", 0)

            dist = _haversine_km(lat1, lon1, lat2, lon2)
            all_pairs.append((prev_name, curr_name, dist))

            if dist >= 15:
                violations.append(f"{day_label} {prev_name}→{curr_name}: {dist:.1f}km (超标, 阈值15km)")

    if not violations:
        logger.info("审查通过: %d 对景点距离均在合理范围", len(all_pairs))
        return {"review_result": "PASS", "review_round": review_round + 1,
                "review_log": [f"审查通过: {len(all_pairs)} 对景点距离均在合理范围"]}

    # 第2步: 构造详细的驳回意见
    review_msg = "REVISE: 以下相邻景点距离超标 (>15km), 请将距离太远的景点拆分到不同天:\n"
    review_msg += "\n".join(f"  - {v}" for v in violations)
    review_msg += "\n调整建议: 将超标景点中较偏远的那个与同方向的景点放在同一天。"

    logger.warning("审查驳回: %d 项超标", len(violations))
    return {
        "review_result": review_msg,
        "review_round": review_round + 1,
        "review_log": [f"审查驳回: {len(violations)} 项超标 — {', '.join(v[0:80] for v in violations[:3])}"],
    }


def _haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Haversine 公式计算两点间距离(公里)"""
    import math
    R = 6371.0
    dlat = math.radians(lat2 - lat1)
    dlon = math.radians(lon2 - lon1)
    a = (math.sin(dlat / 2) ** 2 +
         math.cos(math.radians(lat1)) *
         math.cos(math.radians(lat2)) *
         math.sin(dlon / 2) ** 2)
    c = 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))
    return R * c


def should_revise(state: TripState) -> str:
    """决定审查后的路由: PASS → route_calculator, REVISE → daily_planner"""
    result = state.get("review_result", "PASS")
    review_round = state.get("review_round", 0)

    if "PASS" in result or review_round >= 2:
        return "route_calculator"
    return "daily_planner"


async def route_calculator_node(state: TripState, config: RunnableConfig) -> dict:
    """节点5: 程序批量算路线 (仅在审查 PASS 后执行)"""
    request = state["request"]
    tools = config["configurable"]["tools"]
    daily_plans = state.get("daily_plans", [])

    if not daily_plans:
        return {}

    route_tools = [t for t in tools if "direction" in t.name]
    if not route_tools:
        logger.warning("未找到路线规划工具")
        return {}

    transport_mode = (request.transportation or "").strip()
    driving_tool = next((t for t in route_tools if "driving" in t.name), None)
    transit_tool = next((t for t in route_tools if "transit" in t.name), None)
    walking_tool = next((t for t in route_tools if "walking" in t.name), None)

    primary_tool = walking_tool
    primary_label = "步行"
    if transport_mode in ("自驾", "驾车", "开车"):
        primary_tool = driving_tool
        primary_label = "驾车"
    elif transport_mode in ("公共交通", "公交", "地铁", ""):
        primary_tool = transit_tool
        primary_label = "公共交通"

    fallback_chain = [primary_tool, walking_tool] if primary_tool is not walking_tool else [walking_tool]

    route_cache = get_route_cache()
    total_pairs = 0
    success_pairs = 0
    cache_hits = 0
    for day in daily_plans:
        attrs = day.get("attractions", [])
        for i in range(1, len(attrs)):
            prev = attrs[i - 1]
            curr = attrs[i]
            prev_addr = prev.get("address", "")
            curr_addr = curr.get("address", "")

            if not prev_addr or not curr_addr:
                continue

            total_pairs += 1
            cache_key = f"{prev_addr}|{curr_addr}|{transport_mode}"

            # 检查路线缓存
            cached_route = await route_cache.get(cache_key)
            if cached_route is not None:
                curr["route_from_previous"] = cached_route
                success_pairs += 1
                cache_hits += 1
                continue

            for tool in fallback_chain:
                if tool is None:
                    continue
                try:
                    args = {
                        "origin_address": prev_addr,
                        "destination_address": curr_addr,
                    }
                    if tool is transit_tool or tool is driving_tool:
                        args["origin_city"] = request.city
                        args["destination_city"] = request.city
                    route_result = await tool.ainvoke(args)
                    route_summary = _extract_route_summary(
                        str(route_result), primary_label
                    )
                    curr["route_from_previous"] = route_summary
                    await route_cache.set(cache_key, route_summary)
                    success_pairs += 1
                    break
                except Exception:
                    continue

    if total_pairs > 0 and success_pairs == 0:
        logger.warning("所有路线计算均失败 (%d 对)", total_pairs)
    else:
        logger.info("路线计算完成: %d/%d 对成功 (缓存命中: %d)", success_pairs, total_pairs, cache_hits)

    return {}


def _extract_route_summary(route_text: str, transport_label: str = "步行") -> str:
    """从路线结果中提取简短摘要: 交通方式 + 距离 + 耗时 + 花费

    输入: MCP 返回的 JSON 字符串 或 纯文本
    输出: "公共交通, 约4公里, 约30分钟, 约5元"
    """
    import json as _route_json

    data = None

    # 尝试1: 直接解析 JSON
    try:
        data = _route_json.loads(route_text)
    except (_route_json.JSONDecodeError, TypeError):
        pass

    # 尝试2: MCP ContentBlock 格式 [{'type': 'text', 'text': '{...}'}]
    if data is None:
        try:
            # 用 json.loads 而非 ast.literal_eval (安全性更好)
            # 如果是 Python 字面量格式, 先替换 true/false/null
            cleaned = route_text.replace("'", '"').replace("True", "true").replace("False", "false").replace("None", "null")
            blocks = _route_json.loads(cleaned)
            if isinstance(blocks, list) and blocks:
                inner_text = blocks[0].get("text", "")
                if inner_text:
                    data = _route_json.loads(inner_text)
        except (_route_json.JSONDecodeError, TypeError, ValueError):
            pass

    if data is None:
        route_len = len(route_text)
        if route_len > 100:
            return f"{transport_label}, 距离未知"
        return route_text[:100]

    route = data.get("route", {})
    dist = _to_num(route.get("distance", 0))

    transits = route.get("transits", [])
    paths = route.get("paths", [])
    first = None
    if transits and isinstance(transits, list):
        first = transits[0]
    elif paths and isinstance(paths, list):
        first = paths[0]

    if first is None:
        return f"{transport_label}, 未有路线数据"

    dur = _to_num(first.get("duration", 0))
    cost = _to_num(first.get("cost", 0))

    parts = [transport_label]
    if isinstance(dist, (int, float)) and dist > 0:
        parts.append(f"约{dist / 1000:.1f}公里" if dist >= 1000 else f"约{int(dist)}米")
    else:
        parts.append("距离未知")

    if isinstance(dur, (int, float)) and dur > 0:
        minutes = int(dur // 60)
        parts.append(f"约{minutes}分钟")
    else:
        parts.append("耗时未知")

    if isinstance(cost, (int, float)) and cost > 0:
        parts.append(f"约{int(cost)}元")

    return ", ".join(parts)


def _to_num(val):
    if isinstance(val, (int, float)):
        return val
    if isinstance(val, str):
        try:
            return int(val)
        except ValueError:
            try:
                return float(val)
            except ValueError:
                return 0
    return 0


async def hotel_food_node(state: TripState) -> dict:
    """节点6: 并发调用 mttravel CLI 获取酒店+餐饮+门票价格"""
    request = state["request"]
    daily_plans = state.get("daily_plans", [])
    city = request.city

    if not daily_plans:
        return {"hotel_food_result": ""}

    # 第1步: 收集所有查询任务
    tasks = []

    for day in daily_plans:
        attrs = day.get("attractions", [])
        if not attrs:
            continue

        day_index = day.get("day_index", 0)
        last_attr = attrs[-1]["name"]

        tasks.append((f"第{day_index + 1}天酒店({last_attr}附近)", f"{last_attr}附近的酒店"))

        for j, attr in enumerate(attrs[:2]):
            food_keyword = "本地特色早餐" if j == 0 else "本地特色午餐"
            meal_name = "早餐" if j == 0 else "午餐"
            tasks.append((f"第{day_index + 1}天{meal_name}({attr['name']}附近)", f"{attr['name']}附近的{food_keyword}"))

    # 门票 (前5个不重复景点)
    all_attraction_names = []
    for day in daily_plans:
        for attr in day.get("attractions", []):
            all_attraction_names.append(attr["name"])
    unique_names = list(dict.fromkeys(all_attraction_names))[:5]
    if unique_names:
        tasks.append(("门票价格", f"{'、'.join(unique_names)}门票价格"))

    # 第2步: 并发执行 (return_exceptions=True 避免单个失败取消全部)
    async def _run_one(label: str, query: str) -> str:
        logger.info("mttravel %s: %s", label, query[:50])
        try:
            result = await _asyncio.to_thread(_run_mttravel, city, query)
            max_len = 1500 if "酒店" in label or "门票" in label else 1000
            return f"{label}:\n{result[:max_len]}"
        except Exception as e:
            logger.warning("mttravel %s 失败: %s", label, e)
            return f"{label}: 查询失败 ({e})"

    all_results = await _asyncio.gather(
        *[_run_one(label, query) for label, query in tasks],
        return_exceptions=True
    )

    # 过滤掉 Exception 对象, 保留字符串
    safe_results = []
    for r in all_results:
        if isinstance(r, Exception):
            logger.warning("mttravel 子任务异常: %s", r)
            safe_results.append(f"查询异常: {r}")
        else:
            safe_results.append(r)

    # 追加评分分层上下文
    hotel_ctx = state.get("recalled_hotel_context", "")
    if hotel_ctx:
        safe_results.append(hotel_ctx)

    return {"hotel_food_result": "\n\n".join(safe_results)}


def _run_mttravel(city: str, query: str) -> str:
    """调用 mttravel CLI 并返回 stdout, 含智能重试。

    Windows 上 npm 全局安装的 CLI 是 .cmd 文件, 需要 shell=True 才能找到。
    通过 shlex.quote() 转义参数防止命令注入, 配合 _CITY_PATTERN 正则校验 city。

    重试策略:
      - 网络错误/超时 → 指数退避 (2s→4s→8s), 最多 3 次
      - 鉴权错误 → 立即失败, 不重试
      - 参数错误 → 不重试, 立即失败
      - 其他错误 → 保守重试 2 次
    """
    import shlex

    # city 已在上游 safe_mttravel_command 中做过正则校验
    try:
        _ = safe_mttravel_command(city, query)
    except ValueError as e:
        raise RuntimeError(f"mttravel 参数校验失败: {e}") from e

    cmd = f"mttravel {shlex.quote(city)} {shlex.quote(query)}"

    last_error: Optional[Exception] = None
    retry_delays = [2, 4, 8]  # 指数退避

    for attempt in range(4):  # 首次 + 3 次重试
        if attempt > 0:
            # 错误分类
            category = classify_error(last_error)

            # 鉴权/参数错误不重试
            if category in ("auth", "parameter"):
                logger.error("mttravel 不可重试错误 (类别=%s): %s", category, last_error)
                raise last_error

            # 超时用更长等待
            delay = retry_delays[min(attempt - 1, len(retry_delays) - 1)]
            if isinstance(last_error, subprocess.TimeoutExpired):
                delay *= 2
            logger.warning("mttravel 第 %d 次重试 (延迟 %.1fs): city=%s query=%s", attempt, delay, city, query[:50])
            time.sleep(delay)

        try:
            result = subprocess.run(
                cmd,
                shell=True,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=120,
            )
        except subprocess.TimeoutExpired as e:
            last_error = e
            if attempt >= 3:
                raise RuntimeError(f"mttravel 超时, 已重试 3 次: {city} {query[:50]}") from e
            continue
        except Exception as e:
            last_error = e
            if attempt >= 3:
                raise RuntimeError(f"mttravel 执行失败, 已重试 3 次: {e}") from e
            continue

        if result.returncode != 0:
            stderr = result.stderr[:300]
            err_msg = f"mttravel exit {result.returncode}: {stderr}"

            # 鉴权错误 — 不重试
            if any(kw in stderr for kw in ["鉴权失败", "无效的访问令牌", "Token", "未设置", "access token", "key"]):
                raise RuntimeError(f"mttravel Token 无效或未配置: {stderr}")

            last_error = RuntimeError(err_msg)
            if attempt >= 3:
                raise RuntimeError(f"mttravel 多次失败, 已重试 3 次: {err_msg}") from last_error
            continue

        if attempt > 0:
            logger.info("mttravel 在第 %d 次尝试后成功", attempt + 1)
        return result.stdout

    # 理论上不会到达这里
    assert last_error is not None
    raise last_error


async def final_planner_node(state: TripState, config: RunnableConfig) -> dict:
    """节点7: 整合所有信息,生成最终 JSON 行程

    使用 with_structured_output(TripPlan) 通过 API tool-calling 机制强制结构化输出。
    """
    request = state["request"]
    model = config["configurable"]["model"]

    daily_json = _json.dumps(state.get('daily_plans', []), ensure_ascii=False, indent=2)
    hotel_raw = state.get('hotel_food_result', '无')
    if len(hotel_raw) > 3000:
        hotel_raw = hotel_raw[:3000] + f"\n...(已截断, 原{len(hotel_raw)}字符)"

    planner_prompt = f"""请根据以下信息生成{request.city}的{request.travel_days}天完整旅行计划。

## 基本信息
- 城市: {request.city}
- 日期: {request.start_date} 至 {request.end_date}
- 天数: {request.travel_days}天
- 交通方式: {request.transportation}
- 住宿偏好: {request.accommodation}
- 偏好: {', '.join(request.preferences) if request.preferences else '无'}

## 分天景点与路线
{daily_json}

## 天气信息
{state.get('weather_result', '无天气数据')}

## 酒店、餐饮与门票 (美团真实数据)
{hotel_raw}

要求:
1. 景点门票、酒店价格优先使用美团真实数据
2. 每天2-3个景点
3. 每天必须包含早中晚三餐
4. 温度必须是纯数字,不含单位
5. 景点的经纬度使用 daily_plans 中的真实坐标
6. budget 各字段如实填写
{("额外要求: " + request.free_text_input) if request.free_text_input else ""}"""

    try:
        structured_llm = model.with_structured_output(TripPlan, method="function_calling")
        trip_plan = await structured_llm.ainvoke(planner_prompt)
        logger.info("最终规划生成成功: %d 天", len(trip_plan.days))
        return {"trip_plan": trip_plan}
    except Exception as e:
        logger.error("final_planner 失败: %s", e)
        raise RuntimeError(f"最终规划失败: {e}") from e


async def memory_node(state: TripState) -> dict:
    """节点8: 保存成功方案 + 记录已去景点 + 审查教训"""
    trip_plan = state.get("trip_plan")
    request = state["request"]

    if trip_plan is None:
        return {}

    try:
        svc = await get_memory_service()

        plan_json = trip_plan.model_dump_json()
        svc.save_trip(
            city=request.city,
            travel_days=request.travel_days,
            preferences=request.preferences or [],
            plan_json=plan_json,
            status="planned"
        )

        for day in trip_plan.days:
            for attr in day.attractions:
                svc.add_visited(request.city, attr.name)

        review_result = state.get("review_result", "")
        if "REVISE" in review_result:
            svc.save_lesson(
                city=request.city,
                pattern=review_result[:200],
                reason="审查驳回, 自动记录"
            )

        logger.info("行程记忆已保存")
    except Exception as e:
        # 记忆保存失败不应阻断响应 (非致命)
        logger.error("保存行程到记忆库失败(非致命): %s", e)

    return {}


# ============ 事件记录辅助 ============

async def _record_event(
    event_type: str, city: str, travel_days: int = None,
    duration_seconds: float = None, error_message: str = None
):
    """记录规划事件 (非致命, 失败不影响主流程)"""
    try:
        svc = await get_memory_service()
        svc.record_plan_event(event_type, city, travel_days, duration_seconds, error_message)
    except Exception as e:
        logger.warning("记录规划事件失败(非致命): %s", e)


# ============ 图构建 ============

class TripPlannerGraph:
    """基于 LangGraph 的多角色 Agent 协作旅行规划系统

    10节点图结构 (含 checkpoint + interrupt):
        START
          └→ recall_plan ────────────┐
             recall_hotel ───────────┤  ← 四节点并行
             search_attractions ─────┤
             query_weather ──────────┘
               └→ daily_planner ─→ [⏸ 人工审核] ─→ review_agent
                                                       ├─ PASS ─→ route_calculator → hotel_food → final_planner → memory → END
                                                       └─ REVISE → daily_planner (最多1轮)
    """

    def __init__(self, model, tools):
        self.model = model
        self.tools = tools
        settings = get_settings()
        self._circuit_breaker = CircuitBreaker(
            failure_threshold=settings.circuit_breaker_failures,
            recovery_window=settings.circuit_breaker_window,
        )
        self.graph = self._build_graph()
        logger.info("LangGraph 多角色协作图构建完成, 工具数量=%d", len(tools))

    def _build_graph(self):
        builder = StateGraph(TripState)

        # 10 个节点
        builder.add_node("recall_plan", recall_plan_node)
        builder.add_node("recall_hotel", recall_hotel_node)
        builder.add_node("search_attractions", search_attractions_node)
        builder.add_node("query_weather", query_weather_node)
        builder.add_node("daily_planner", daily_planner_node)
        builder.add_node("review_agent", review_agent_node)
        builder.add_node("route_calculator", route_calculator_node)
        builder.add_node("hotel_food", hotel_food_node)
        builder.add_node("final_planner", final_planner_node)
        builder.add_node("memory", memory_node)

        # 边: 四节点并行启动
        builder.add_edge(START, "recall_plan")
        builder.add_edge(START, "recall_hotel")
        builder.add_edge(START, "search_attractions")
        builder.add_edge(START, "query_weather")

        # 汇聚点: daily_planner 需要 recall_plan + search_attractions + query_weather
        builder.add_edge("recall_plan", "daily_planner")
        builder.add_edge("search_attractions", "daily_planner")
        builder.add_edge("query_weather", "daily_planner")

        # hotel_food 需要 recall_hotel + daily_plans (通过 route_calculator 间接)
        # 注意: recall_hotel 直接注入 hotel_food, 不需要等分天规划
        builder.add_edge("recall_hotel", "hotel_food")

        builder.add_edge("daily_planner", "review_agent")

        builder.add_conditional_edges(
            "review_agent",
            should_revise,
            {
                "route_calculator": "route_calculator",
                "daily_planner": "daily_planner",
            }
        )

        builder.add_edge("route_calculator", "hotel_food")
        builder.add_edge("hotel_food", "final_planner")
        builder.add_edge("final_planner", "memory")
        builder.add_edge("memory", END)

        # 编译: 带 checkpointer 和人工审核中断
        return builder.compile(
            checkpointer=MemorySaver(),
            interrupt_before=["review_agent"],
        )

    def _check_circuit_breaker(self):
        if self._circuit_breaker.is_open:
            raise RuntimeError(
                f"熔断器已打开: 系统连续失败, 请稍后再试。"
                f"熔断窗口: {self._circuit_breaker.recovery_window}秒"
            )

    def _make_initial_state(self, request: TripRequest) -> TripState:
        """构造初始状态 (纯业务数据, model/tools 通过 config 注入)"""
        return {
            "request": request,
            "attractions_result": "",
            "weather_result": "",
            "daily_plans": [],
            "review_result": "",
            "review_round": 0,
            "review_log": [],
            "recalled_plan_context": "",
            "recalled_hotel_context": "",
            "hotel_food_result": "",
            "trip_plan": None,
            "error": "",
        }

    def _make_config(self, thread_id: str = None) -> dict:
        """构造包含运行时依赖的 RunnableConfig"""
        import uuid
        return {
            "configurable": {
                "model": self.model,
                "tools": self.tools,
                "thread_id": thread_id or str(uuid.uuid4()),
            }
        }

    async def plan_trip(self, request: TripRequest) -> TripPlan:
        self._check_circuit_breaker()

        logger.info("开始规划: city=%s, days=%s, start=%s, end=%s",
                     request.city, request.travel_days, request.start_date, request.end_date)
        logger.info("偏好: %s", ', '.join(request.preferences) if request.preferences else '无')

        await _record_event("started", request.city, request.travel_days)

        initial_state = self._make_initial_state(request)
        config = self._make_config()

        settings = get_settings()
        t_start = time.time()

        try:
            final_state = await _asyncio.wait_for(
                self.graph.ainvoke(initial_state, config),
                timeout=settings.request_timeout_seconds,
            )
            trip_plan = final_state.get("trip_plan")
            error_msg = final_state.get("error", "")

            if trip_plan is None:
                raise RuntimeError(error_msg or "图执行完成但未生成 trip_plan")

            elapsed = time.time() - t_start
            logger.info("规划完成: 耗时 %.1f秒, %d天行程", elapsed, len(trip_plan.days))
            self._circuit_breaker.success()
            await _record_event("completed", request.city, request.travel_days, elapsed)
            return trip_plan

        except _asyncio.TimeoutError:
            elapsed = time.time() - t_start
            self._circuit_breaker.failure()
            logger.error("规划超时: %.1f秒 (阈值: %s秒)", elapsed, settings.request_timeout_seconds)
            await _record_event("timeout", request.city, request.travel_days, elapsed,
                               f"超时 ({settings.request_timeout_seconds}秒)")
            raise RuntimeError(
                f"旅行规划超时 ({settings.request_timeout_seconds}秒), 请简化条件后重试"
            ) from None

        except Exception as e:
            elapsed = time.time() - t_start
            self._circuit_breaker.failure()
            logger.error("规划失败: %.1f秒, 错误: %s", elapsed, e)
            await _record_event("failed", request.city, request.travel_days, elapsed, str(e))
            raise

    async def plan_trip_stream(self, request: TripRequest):
        """流式规划: 通过 SSE 推送节点执行进度, 最后推送完整结果"""
        self._check_circuit_breaker()

        logger.info("开始流式规划: city=%s, days=%s", request.city, request.travel_days)
        await _record_event("started", request.city, request.travel_days)

        initial_state = self._make_initial_state(request)
        config = self._make_config()

        # 节点名 → 中文描述映射
        node_labels = {
            "recall_plan": "正在加载历史偏好...",
            "recall_hotel": "正在加载酒店评分...",
            "search_attractions": "正在搜索景点...",
            "query_weather": "正在查询天气...",
            "daily_planner": "正在规划日程...",
            "review_agent": "正在审查路线合理性...",
            "route_calculator": "正在计算出行路线...",
            "hotel_food": "正在查询酒店与餐饮...",
            "final_planner": "正在生成最终行程...",
            "memory": "正在保存行程记录...",
        }

        settings = get_settings()
        t_start = time.time()

        try:
            last_node = None
            async for event in self.graph.astream_events(initial_state, config, version="v2"):
                kind = event["event"]
                name = event.get("name", "")

                if kind == "on_chain_start" and name in node_labels:
                    last_node = name
                    yield {
                        "type": "progress",
                        "node": name,
                        "label": node_labels[name],
                        "status": "running",
                    }

                elif kind == "on_chain_end" and name in node_labels:
                    yield {
                        "type": "progress",
                        "node": name,
                        "label": node_labels[name],
                        "status": "done",
                    }

                elif kind == "on_chain_end" and name == "LangGraph":
                    pass

            # astream_events 结束后, 用 ainvoke 获取最终 state
            final_state = await self.graph.ainvoke(initial_state, config)
            trip_plan = final_state.get("trip_plan")
            error_msg = final_state.get("error", "")

            if trip_plan is None:
                raise RuntimeError(error_msg or "图执行完成但未生成 trip_plan")

            elapsed = time.time() - t_start
            logger.info("流式规划完成: 耗时 %.1f秒, %d天行程", elapsed, len(trip_plan.days))
            self._circuit_breaker.success()
            await _record_event("completed", request.city, request.travel_days, elapsed)

            yield {
                "type": "complete",
                "data": trip_plan.model_dump(mode="json"),
                "elapsed_seconds": round(elapsed, 1),
            }

        except _asyncio.TimeoutError:
            elapsed = time.time() - t_start
            self._circuit_breaker.failure()
            await _record_event("timeout", request.city, request.travel_days, elapsed,
                               f"超时 ({settings.request_timeout_seconds}秒)")
            yield {
                "type": "error",
                "message": f"旅行规划超时 ({settings.request_timeout_seconds}秒), 请简化条件后重试",
                "elapsed_seconds": round(elapsed, 1),
            }

        except Exception as e:
            elapsed = time.time() - t_start
            self._circuit_breaker.failure()
            logger.error("流式规划失败: %.1f秒, 错误: %s", elapsed, e)
            await _record_event("failed", request.city, request.travel_days, elapsed, str(e))
            yield {
                "type": "error",
                "message": str(e),
                "elapsed_seconds": round(elapsed, 1),
            }

    async def plan_trip_resume(self, thread_id: str, approved: bool = True, adjustments: dict = None) -> TripPlan:
        """人工审核后恢复执行

        在 interrupt_before=["review_agent"] 处暂停后,
        用户可以确认分天方案或手动调整后继续。

        Args:
            thread_id: checkpoint 恢复用的线程 ID
            approved: 是否批准当前分天方案
            adjustments: 手动调整后的分天方案 (可选)
        """
        config = self._make_config(thread_id=thread_id)

        if adjustments:
            # 使用用户调整后的分天方案覆盖 state
            await self.graph.aupdate_state(config, {"daily_plans": adjustments, "review_log": ["人工调整分天方案"]})
            logger.info("人工审核: 用户手动调整分天方案, thread_id=%s", thread_id)
        elif approved:
            logger.info("人工审核: 用户批准分天方案, thread_id=%s", thread_id)
        else:
            raise RuntimeError("人工审核未通过且未提供调整方案")

        settings = get_settings()
        t_start = time.time()

        try:
            # 从当前 checkpoint 继续执行 (传入 None 作为 input 表示继续, 不重新开始)
            final_state = await _asyncio.wait_for(
                self.graph.ainvoke(None, config),
                timeout=settings.request_timeout_seconds,
            )
            trip_plan = final_state.get("trip_plan")
            if trip_plan is None:
                raise RuntimeError("恢复执行完成但未生成 trip_plan")

            elapsed = time.time() - t_start
            logger.info("恢复执行完成: 耗时 %.1f秒, %d天行程", elapsed, len(trip_plan.days))
            self._circuit_breaker.success()
            return trip_plan

        except _asyncio.TimeoutError:
            elapsed = time.time() - t_start
            self._circuit_breaker.failure()
            raise RuntimeError(f"恢复执行超时 ({settings.request_timeout_seconds}秒)") from None
        except Exception as e:
            elapsed = time.time() - t_start
            self._circuit_breaker.failure()
            logger.error("恢复执行失败: %.1f秒, 错误: %s", elapsed, e)
            raise


# 全局图实例
_trip_planner_graph: Optional[TripPlannerGraph] = None
_graph_lock = _asyncio.Lock()


async def get_trip_planner_graph() -> TripPlannerGraph:
    """获取 TripPlannerGraph 实例(异步单例, 无竞态)"""
    global _trip_planner_graph

    if _trip_planner_graph is not None:
        return _trip_planner_graph

    async with _graph_lock:
        if _trip_planner_graph is not None:
            return _trip_planner_graph

        from ..services.llm_service import get_llm
        from ..services.amap_service import get_amap_tools

        llm = get_llm()
        tools = await get_amap_tools()
        _trip_planner_graph = TripPlannerGraph(model=llm, tools=tools)
        logger.info("TripPlannerGraph 单例创建完成")

    return _trip_planner_graph
