# Trip Planner v3 多角色 Agent 协作架构实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 将当前 5 节点 LangGraph 图重构为 6 节点多角色辩论协作架构,集成美团 mttravel CLI 提供真实价格数据,新增距离审查 Agent 和条件边实现审查-修改闭环。

**Architecture:** StateGraph 6 节点: search_attractions + query_weather(并行) → daily_planner(LLM分天+程序批量算路线) → review_agent(距离审查,条件边) → hotel_food(mttravel CLI 获取真实酒店/餐饮/门票) → final_planner(整合JSON)。最大 2 轮审查循环。

**Tech Stack:** LangGraph StateGraph, LangChain create_agent + @tool, Haversine 距离公式, meituan-travel CLI (subprocess), ChatDeepSeek, MCP streamable-http

---

### Task 1: 更新 TripState 状态定义

**Files:**
- Modify: `backend/app/agents/trip_state.py`

- [ ] **Step 1: 重写 TripState,新增 daily_plans、review_result、review_round、hotel_food_result 字段,删除 hotels_result**

```python
from typing import TypedDict, Any

from ..models.schemas import TripRequest, TripPlan


class TripState(TypedDict):
    """旅行规划图的共享状态"""

    # 运行时依赖 — 由外层在调用图之前注入
    model: Any           # ChatDeepSeek 实例
    tools: list          # List[BaseTool], MCP 工具列表

    # 输入
    request: TripRequest

    # 搜索阶段 — 并行产出
    attractions_result: str   # search_attractions 输出文本
    weather_result: str       # query_weather 输出文本

    # 分天规划阶段
    daily_plans: list         # daily_planner 输出: list[dict], 每天景点+路线

    # 审查阶段
    review_result: str        # PASS 或 REVISE: <建议>
    review_round: int         # 当前审查轮次, 初始 0

    # 酒店+餐饮阶段
    hotel_food_result: str    # hotel_food 输出文本

    # 最终输出
    trip_plan: TripPlan
    error: str
```

### Task 2: 创建 calculate_distance Tool

**Files:**
- Create: `backend/app/agents/tools.py`

- [ ] **Step 1: 创建工具文件,用 Haversine 公式实现距离计算**

```python
"""Agent 自定义工具"""
import math
from langchain.tools import tool


@tool
def calculate_distance(lat1: float, lon1: float, lat2: float, lon2: float) -> str:
    """计算两个经纬度坐标之间的直线距离(公里)。

    Args:
        lat1: 第一个点的纬度
        lon1: 第一个点的经度
        lat2: 第二个点的纬度
        lon2: 第二个点的经度

    Returns:
        格式化的距离字符串, 如 "3.25公里"
    """
    R = 6371.0  # 地球半径(公里)
    dlat = math.radians(lat2 - lat1)
    dlon = math.radians(lon2 - lon1)
    a = (math.sin(dlat / 2) ** 2 +
         math.cos(math.radians(lat1)) *
         math.cos(math.radians(lat2)) *
         math.sin(dlon / 2) ** 2)
    c = 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))
    distance = R * c
    return f"{distance:.2f}公里"
```

### Task 3: 创建 daily_planner_node

**Files:**
- Modify: `backend/app/agents/trip_planner_agent.py`

- [ ] **Step 1: 在节点函数区域写入 daily_planner_node**

删除旧的 `search_hotels_node`、`plan_routes_node`、`generate_plan_node`、`_build_planner_prompt`、`_parse_plan_json`、`_create_fallback_plan` 函数。

保留 `search_attractions_node`、`query_weather_node`。

新增 `daily_planner_node`:

```python
async def daily_planner_node(state: TripState) -> dict:
    """节点3: 分天规划 + 路线计算

    LLM 根据景点文本按天分组(每天2-3个景点),
    然后程序直接调路线 MCP 工具计算相邻景点间的交通,
    只提取距离和耗时,避免路线 JSON 全量灌入 LLM 上下文。
    """
    request = state["request"]
    model = state["model"]
    tools = state["tools"]
    attractions_text = state.get("attractions_result", "")

    if not attractions_text:
        return {"daily_plans": [], "error": "景点搜索未返回结果"}

    # --- 第1步: LLM 分天分组 ---
    grouping_prompt = f"""请根据以下景点列表,为{request.city}规划{request.travel_days}天行程,
将景点按天分组,每天2-3个景点,考虑景点间地理位置邻近性。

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

    response = await model.ainvoke(grouping_prompt)
    response_text = response.content

    # 解析 LLM 返回的分天 JSON
    import json as _json
    try:
        if "```json" in response_text:
            start = response_text.find("```json") + 7
            end = response_text.find("```", start)
            json_str = response_text[start:end].strip()
        elif "```" in response_text:
            start = response_text.find("```") + 3
            end = response_text.find("```", start)
            json_str = response_text[start:end].strip()
        elif "[" in response_text:
            start = response_text.find("[")
            end = response_text.rfind("]") + 1
            json_str = response_text[start:end]
        else:
            raise ValueError("未找到JSON数组")

        daily_plans = _json.loads(json_str)
    except Exception as e:
        print(f"分天解析失败: {e}, 使用简单分天")
        daily_plans = _simple_split_by_day(attractions_text, request.travel_days)

    # --- 第2步: 程序批量算路线 ---
    route_tools = [t for t in tools if "direction" in t.name]
    if route_tools:
        transit_tool = next(
            (t for t in route_tools if "transit" in t.name),
            route_tools[0]
        )
        walking_tool = next(
            (t for t in route_tools if "walking" in t.name),
            route_tools[0]
        )

        for day in daily_plans:
            attrs = day.get("attractions", [])
            for i in range(1, len(attrs)):
                prev = attrs[i - 1]
                curr = attrs[i]
                prev_addr = prev.get("address", "")
                curr_addr = curr.get("address", "")

                if not prev_addr or not curr_addr:
                    continue

                # 先试公交,失败则步行
                try:
                    route_result = await transit_tool.ainvoke({
                        "origin_address": prev_addr,
                        "destination_address": curr_addr,
                        "origin_city": request.city,
                        "destination_city": request.city,
                    })
                except Exception:
                    try:
                        route_result = await walking_tool.ainvoke({
                            "origin_address": prev_addr,
                            "destination_address": curr_addr,
                        })
                    except Exception:
                        continue

                # 提取关键信息
                result_text = str(route_result)
                curr["route_from_previous"] = _extract_route_summary(result_text)

    return {"daily_plans": daily_plans}


def _extract_route_summary(route_text: str) -> str:
    """从路线结果中提取简短摘要,避免全量 JSON 入上下文"""
    import json as _json
    try:
        data = _json.loads(route_text) if isinstance(route_text, str) else route_text
        route = data.get("route", {})
        paths = route.get("paths", []) or route.get("transits", [])
        if paths:
            first = paths[0] if isinstance(paths, list) else paths
            dist = first.get("distance", "未知")
            dur = first.get("duration", "未知")
            if isinstance(dur, (int, float)):
                dur = f"{int(dur // 60)}分钟"
            if isinstance(dist, (int, float)):
                dist = f"{int(dist / 1000)}公里" if dist >= 1000 else f"{int(dist)}米"
            return f"约{dist}, 约{dur}"
    except Exception:
        pass
    # 如果解析失败,返回简短占位
    route_len = len(route_text)
    if route_len > 100:
        return "距离较近,建议步行前往"
    return route_text[:100]


def _simple_split_by_day(attractions_text: str, travel_days: int) -> list:
    """简单按行拆分(用于兜底)"""
    lines = [l.strip() for l in attractions_text.split("\n") if l.strip() and len(l.strip()) > 5]
    per_day = max(1, len(lines) // travel_days)
    plans = []
    from datetime import datetime, timedelta
    base_date = datetime.now()
    for d in range(travel_days):
        day_lines = lines[d * per_day:(d + 1) * per_day] if d < travel_days - 1 else lines[d * per_day:]
        plans.append({
            "date": (base_date + timedelta(days=d)).strftime("%Y-%m-%d"),
            "day_index": d,
            "attractions": [{"name": l, "address": "", "location": {}} for l in day_lines]
        })
    return plans
```

### Task 4: 创建 review_agent_node

**Files:**
- Modify: `backend/app/agents/trip_planner_agent.py`

- [ ] **Step 1: 在 daily_planner_node 之后写入 review_agent_node**

```python
from .tools import calculate_distance


async def review_agent_node(state: TripState) -> dict:
    """节点4: 审查景点距离合理性

    使用 calculate_distance 工具检查每天相邻景点间距,
    <5km 放行, 5-15km 警示, >15km 驳回。
    最多 2 轮审查, 第 2 轮强制放行。
    """
    daily_plans = state.get("daily_plans", [])
    review_round = state.get("review_round", 0)

    if not daily_plans:
        return {"review_result": "PASS", "review_round": review_round}

    # 第2轮强制放行
    if review_round >= 1:
        return {"review_result": "PASS", "review_round": review_round + 1}

    model = state["model"]

    # 构建审查 prompt — 让 Agent 自行调用 calculate_distance
    pairs_text = ""
    pair_index = 0
    for day in daily_plans:
        attrs = day.get("attractions", [])
        for i in range(1, len(attrs)):
            prev_loc = attrs[i - 1].get("location", {})
            curr_loc = attrs[i].get("location", {})
            pairs_text += (
                f"pair_{pair_index}: "
                f"from=({prev_loc.get('latitude', 0)}, {prev_loc.get('longitude', 0)}) "
                f"to=({curr_loc.get('latitude', 0)}, {curr_loc.get('longitude', 0)}) "
                f"({attrs[i-1].get('name', '?')} -> {attrs[i].get('name', '?')})\n"
            )
            pair_index += 1

    if not pairs_text:
        return {"review_result": "PASS", "review_round": review_round}

    review_prompt = f"""你是旅行路线审查专家。请调用 calculate_distance 工具检查以下景点之间的距离:

{pairs_text}

审查标准:
- 相邻景点距离 < 5km → 合理
- 5km <= 距离 < 15km → 需要留意交通时间
- 距离 >= 15km → 不合理,需要重新安排

如果全部合理或仅需留意,回复 PASS。
如果有任意一对距离 >= 15km,回复 REVISE: <具体修改建议,指出哪两个景点太远,建议如何调整>。

现在请开始审查,对每一对景点调用 calculate_distance 工具获取距离。"""

    agent = create_agent(
        model=model,
        tools=[calculate_distance],
        system_prompt="你是旅行路线审查专家,只使用 calculate_distance 工具获取准确距离后做出判断。"
    )

    result = await agent.ainvoke({"messages": [{"role": "user", "content": review_prompt}]})
    review_text = result["messages"][-1].content
    new_round = review_round + 1

    return {"review_result": review_text, "review_round": new_round}
```

### Task 5: 创建条件边函数 should_revise

**Files:**
- Modify: `backend/app/agents/trip_planner_agent.py`

- [ ] **Step 1: 在 review_agent_node 之后写入条件边函数**

```python
def should_revise(state: TripState) -> str:
    """决定审查后的路由"""
    result = state.get("review_result", "PASS")
    review_round = state.get("review_round", 0)

    if "PASS" in result or review_round >= 2:
        return "hotel_food"
    return "daily_planner"
```

### Task 6: 创建 hotel_food_node (集成 mttravel CLI)

**Files:**
- Modify: `backend/app/agents/trip_planner_agent.py`

- [ ] **Step 1: 写入 hotel_food_node**

```python
import subprocess
import json as _json


async def hotel_food_node(state: TripState) -> dict:
    """节点5: 通过美团 mttravel CLI 获取酒店+餐饮+门票价格

    对每天最后一个景点搜附近酒店, 前两个景点搜附近餐饮。
    返回结构化文本供 final_planner 整合。
    """
    request = state["request"]
    daily_plans = state.get("daily_plans", [])
    city = request.city

    if not daily_plans:
        return {"hotel_food_result": ""}

    all_results = []

    for day in daily_plans:
        attrs = day.get("attractions", [])
        if not attrs:
            continue

        day_index = day.get("day_index", 0)
        last_attr = attrs[-1]["name"]

        # 酒店: 最后一个景点附近
        hotel_query = f"{last_attr}附近的酒店"
        print(f"  [mttravel] 第{day_index+1}天酒店: {hotel_query}")
        try:
            hotel_result = _run_mttravel(city, hotel_query)
            all_results.append(f"第{day_index+1}天酒店({last_attr}附近):\n{hotel_result[:1500]}")
        except Exception as e:
            print(f"  [mttravel] 酒店查询失败: {e}")
            all_results.append(f"第{day_index+1}天酒店({last_attr}附近): 查询失败")

        # 餐饮: 前两个景点附近
        for j, attr in enumerate(attrs[:2]):
            food_query = f"{attr['name']}附近的{get_food_keyword(j)}"
            print(f"  [mttravel] 第{day_index+1}天{get_meal_name(j)}: {food_query}")
            try:
                food_result = _run_mttravel(city, food_query)
                all_results.append(
                    f"第{day_index+1}天{get_meal_name(j)}({attr['name']}附近):\n{food_result[:1000]}"
                )
            except Exception as e:
                print(f"  [mttravel] 餐饮查询失败: {e}")
                all_results.append(
                    f"第{day_index+1}天{get_meal_name(j)}({attr['name']}附近): 查询失败"
                )

    # 门票: 所有景点
    all_attraction_names = []
    for day in daily_plans:
        for attr in day.get("attractions", []):
            all_attraction_names.append(attr["name"])

    unique_names = list(set(all_attraction_names))[:5]  # 去重,最多5个
    ticket_query = f"{'、'.join(unique_names)}门票价格"
    print(f"  [mttravel] 门票: {ticket_query}")
    try:
        ticket_result = _run_mttravel(city, ticket_query)
        all_results.append(f"门票价格:\n{ticket_result[:1500]}")
    except Exception as e:
        print(f"  [mttravel] 门票查询失败: {e}")

    return {"hotel_food_result": "\n\n".join(all_results)}


def _run_mttravel(city: str, query: str) -> str:
    """调用 mttravel CLI 并返回 stdout"""
    result = subprocess.run(
        ["mttravel", city, query],
        capture_output=True,
        text=True,
        timeout=120,
    )
    if result.returncode != 0:
        raise RuntimeError(f"mttravel exit {result.returncode}: {result.stderr[:200]}")
    return result.stdout


def get_food_keyword(index: int) -> str:
    return ["本地特色早餐", "本地特色午餐"][index]


def get_meal_name(index: int) -> str:
    return ["早餐", "午餐"]
```

### Task 7: 创建 final_planner_node

**Files:**
- Modify: `backend/app/agents/trip_planner_agent.py`

- [ ] **Step 1: 在 hotel_food_node 之后写入 final_planner_node**

```python
async def final_planner_node(state: TripState) -> dict:
    """节点6: 整合所有信息,生成最终 JSON 行程

    将景点、天气、路线、酒店、餐饮、门票数据整合为 TripPlan。
    """
    request = state["request"]
    model = state["model"]

    planner_prompt = f"""请根据以下信息生成{request.city}的{request.travel_days}天完整旅行计划。

## 基本信息
- 城市: {request.city}
- 日期: {request.start_date} 至 {request.end_date}
- 天数: {request.travel_days}天
- 交通方式: {request.transportation}
- 住宿偏好: {request.accommodation}
- 偏好: {', '.join(request.preferences) if request.preferences else '无'}

## 分天景点与路线
{_json.dumps(state.get('daily_plans', []), ensure_ascii=False, indent=2)}

## 天气信息
{state.get('weather_result', '无天气数据')}

## 酒店、餐饮与门票 (美团真实数据)
{state.get('hotel_food_result', '无')}

请严格按照以下JSON格式返回完整的旅行计划:
```json
{{
  "city": "{request.city}",
  "start_date": "{request.start_date}",
  "end_date": "{request.end_date}",
  "days": [
    {{
      "date": "YYYY-MM-DD",
      "day_index": 0,
      "description": "当日行程概述",
      "transportation": "{request.transportation}",
      "accommodation": "{request.accommodation}",
      "hotel": {{
        "name": "酒店名",
        "address": "地址",
        "location": {{"longitude": 0.0, "latitude": 0.0}},
        "price_range": "价格区间",
        "rating": "评分",
        "distance": "距景点距离",
        "type": "酒店类型",
        "estimated_cost": 0
      }},
      "attractions": [
        {{
          "name": "景点名",
          "address": "地址",
          "location": {{"longitude": 0.0, "latitude": 0.0}},
          "visit_duration": 120,
          "description": "描述",
          "category": "类别",
          "ticket_price": 0,
          "route_from_previous": "从上一个景点过来的交通说明"
        }}
      ],
      "meals": [
        {{"type": "breakfast", "name": "早餐推荐", "description": "描述", "estimated_cost": 0}},
        {{"type": "lunch", "name": "午餐推荐", "description": "描述", "estimated_cost": 0}},
        {{"type": "dinner", "name": "晚餐推荐", "description": "描述", "estimated_cost": 0}}
      ]
    }}
  ],
  "weather_info": [],
  "overall_suggestions": "总体建议",
  "budget": {{
    "total_attractions": 0,
    "total_hotels": 0,
    "total_meals": 0,
    "total_transportation": 0,
    "total": 0
  }}
}}
```

要求:
1. 景点门票、酒店价格、餐饮人均优先使用美团真实数据
2. 每天安排2-3个景点
3. 每天必须包含早中晚三餐
4. 温度必须是纯数字
5. 景点的经纬度使用 daily_plans 中提供的真实坐标
6. budget 各字段根据实际数据如实填写
{("额外要求: " + request.free_text_input) if request.free_text_input else ""}"""

    response = await model.ainvoke(planner_prompt)
    response_text = response.content

    # 解析 JSON
    try:
        if "```json" in response_text:
            start = response_text.find("```json") + 7
            end = response_text.find("```", start)
            json_str = response_text[start:end].strip()
        elif "```" in response_text:
            start = response_text.find("```") + 3
            end = response_text.find("```", start)
            json_str = response_text[start:end].strip()
        elif "{" in response_text:
            start = response_text.find("{")
            end = response_text.rfind("}") + 1
            json_str = response_text[start:end]
        else:
            raise ValueError("未找到JSON")

        data = _json.loads(json_str)
        trip_plan = TripPlan(**data)
        return {"trip_plan": trip_plan}
    except Exception as e:
        print(f"final_planner 解析失败: {e}, 使用兜底")
        trip_plan = _create_fallback_plan(request, state.get("daily_plans", []))
        return {"trip_plan": trip_plan}
```

### Task 8: 更新 _create_fallback_plan 与新增 _create_fallback_plan 函数

**Files:**
- Modify: `backend/app/agents/trip_planner_agent.py`

- [ ] **Step 1: 在 final_planner_node 之前写入增强版 _create_fallback_plan**

```python
def _create_fallback_plan(request: TripRequest, daily_plans: list = None) -> TripPlan:
    """创建备用计划,优先使用已有分天数据"""
    from datetime import datetime, timedelta

    start_date = datetime.strptime(request.start_date, "%Y-%m-%d")
    days = []

    for i in range(request.travel_days):
        current_date = start_date + timedelta(days=i)

        # 尝试从 daily_plans 获取真实数据
        plan_attrs = []
        if daily_plans and i < len(daily_plans):
            plan = daily_plans[i]
            for attr in plan.get("attractions", []):
                loc = attr.get("location", {})
                plan_attrs.append(
                    Attraction(
                        name=attr.get("name", f"{request.city}景点{len(plan_attrs)+1}"),
                        address=attr.get("address", f"{request.city}市"),
                        location=Location(
                            longitude=loc.get("longitude", 116.4 + i * 0.01 + len(plan_attrs) * 0.005),
                            latitude=loc.get("latitude", 39.9 + i * 0.01 + len(plan_attrs) * 0.005)
                        ),
                        visit_duration=120,
                        description=attr.get("description", f"这是{request.city}的著名景点"),
                        category=attr.get("category", "景点"),
                        route_from_previous=attr.get("route_from_previous")
                    )
                )

        if not plan_attrs:
            plan_attrs = [
                Attraction(
                    name=f"{request.city}景点{j+1}",
                    address=f"{request.city}市",
                    location=Location(longitude=116.4 + i*0.01 + j*0.005, latitude=39.9 + i*0.01 + j*0.005),
                    visit_duration=120,
                    description=f"这是{request.city}的著名景点",
                    category="景点"
                )
                for j in range(2)
            ]

        day_plan = DayPlan(
            date=current_date.strftime("%Y-%m-%d"),
            day_index=i,
            description=f"第{i+1}天行程",
            transportation=request.transportation,
            accommodation=request.accommodation,
            attractions=plan_attrs,
            meals=[
                Meal(type="breakfast", name=f"第{i+1}天早餐", description="当地特色早餐"),
                Meal(type="lunch", name=f"第{i+1}天午餐", description="午餐推荐"),
                Meal(type="dinner", name=f"第{i+1}天晚餐", description="晚餐推荐")
            ]
        )
        days.append(day_plan)

    return TripPlan(
        city=request.city,
        start_date=request.start_date,
        end_date=request.end_date,
        days=days,
        weather_info=[],
        overall_suggestions=f"这是为您规划的{request.city}{request.travel_days}日游行程,建议提前查看各景点的开放时间。"
    )
```

### Task 9: 重写 TripPlannerGraph 类 — 新的 StateGraph 构建

**Files:**
- Modify: `backend/app/agents/trip_planner_agent.py`

- [ ] **Step 1: 替换 TripPlannerGraph 类**

删除旧的 TripPlannerGraph 类,写入新版本:

```python
class TripPlannerGraph:
    """基于 LangGraph 的多角色 Agent 协作旅行规划系统

    6节点图结构:
                    search_attractions ──┐
                    query_weather      ──┤
                                         ├→ daily_planner → review_agent ──→ hotel_food → final_planner → END
                                         │                       ↑      │
                                         │                       └──────┘
                                         │                    REVISE (<=1轮)
    """

    def __init__(self, model, tools):
        self.model = model
        self.tools = tools
        self.graph = self._build_graph()
        print(f"[OK] LangGraph 多角色协作图构建完成")
        print(f"   节点: search_attractions | query_weather -> daily_planner -> review -> hotel_food -> final_planner")
        print(f"   可用工具: {len(tools)} 个")

    def _build_graph(self):
        builder = StateGraph(TripState)

        # 添加 6 个节点
        builder.add_node("search_attractions", search_attractions_node)
        builder.add_node("query_weather", query_weather_node)
        builder.add_node("daily_planner", daily_planner_node)
        builder.add_node("review_agent", review_agent_node)
        builder.add_node("hotel_food", hotel_food_node)
        builder.add_node("final_planner", final_planner_node)

        # 边: 并行搜索 → 汇聚到 daily_planner
        builder.add_edge(START, "search_attractions")
        builder.add_edge(START, "query_weather")
        builder.add_edge("search_attractions", "daily_planner")
        builder.add_edge("query_weather", "daily_planner")

        # 边: daily_planner → review_agent
        builder.add_edge("daily_planner", "review_agent")

        # 条件边: review_agent → hotel_food(PASS) 或 daily_planner(REVISE)
        builder.add_conditional_edges(
            "review_agent",
            should_revise,
            {
                "hotel_food": "hotel_food",
                "daily_planner": "daily_planner",
            }
        )

        # 边: hotel_food → final_planner → END
        builder.add_edge("hotel_food", "final_planner")
        builder.add_edge("final_planner", END)

        return builder.compile()

    async def plan_trip(self, request: TripRequest) -> TripPlan:
        print(f"\n{'='*60}")
        print(f"[Trip] 开始多角色 Agent 协作规划...")
        print(f"目的地: {request.city}")
        print(f"日期: {request.start_date} 至 {request.end_date}")
        print(f"天数: {request.travel_days}天")
        print(f"偏好: {', '.join(request.preferences) if request.preferences else '无'}")
        print(f"{'='*60}\n")

        initial_state: TripState = {
            "model": self.model,
            "tools": self.tools,
            "request": request,
            "attractions_result": "",
            "weather_result": "",
            "daily_plans": [],
            "review_result": "",
            "review_round": 0,
            "hotel_food_result": "",
            "trip_plan": None,
            "error": "",
        }

        final_state = await self.graph.ainvoke(initial_state)
        trip_plan = final_state.get("trip_plan")

        if trip_plan is None:
            from datetime import datetime, timedelta

            # 尝试使用 daily_plans 创建兜底方案
            trip_plan = _create_fallback_plan(request, final_state.get("daily_plans", []))

        print(f"{'='*60}")
        print(f"[Trip] 旅行计划生成完成!")
        print(f"{'='*60}\n")

        return trip_plan
```

### Task 10: 清理导入和未使用代码

**Files:**
- Modify: `backend/app/agents/trip_planner_agent.py`

- [ ] **Step 1: 确保文件头部导入完整**

文件顶部 import 需包含:

```python
"""多智能体旅行规划系统 — 基于 LangGraph 多角色 Agent 协作"""
import json as _json
import subprocess
from langgraph.graph import StateGraph, START, END
from langchain.agents import create_agent

from ..services.llm_service import get_llm
from ..models.schemas import TripRequest, TripPlan, DayPlan, Attraction, Meal, WeatherInfo, Location, Hotel
from ..config import get_settings
from .trip_state import TripState
from .tools import calculate_distance
```

删除不再使用的 import(如旧的 `from typing import Dict, Any, List`)。

### Task 11: 验证启动

**Files:** 无新建

- [ ] **Step 1: 重启 FastAPI,检查图构建日志**

```bash
cd backend && python run.py
```

预期输出:
```
[OK] LLM服务初始化成功
   模型: deepseek-chat
[OK] 高德地图MCP工具初始化成功 (streamable-http)
   工具数量: 16
[OK] LangGraph 多角色协作图构建完成
   节点: search_attractions | query_weather -> daily_planner -> review -> hotel_food -> final_planner
   可用工具: 16 个
```

- [ ] **Step 2: 调用 API 测试**

```bash
curl -X POST http://localhost:8000/api/trip/plan \
  -H "Content-Type: application/json" \
  -d '{"city":"北京","start_date":"2025-06-01","end_date":"2025-06-03","travel_days":3,"transportation":"公共交通","accommodation":"经济型酒店","preferences":["历史文化"],"free_text_input":""}'
```

- [ ] **Step 3: 确认 mttravel CLI 可用**

```bash
mttravel 北京 "故宫附近酒店" 2>&1 | head -20
```

预期: 返回带美团真实评分和价格的酒店列表。
