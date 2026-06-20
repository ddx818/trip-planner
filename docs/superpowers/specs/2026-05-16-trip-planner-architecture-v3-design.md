# 旅行规划图 v3 设计文档

## 概述

在 v2 基础上增加美团真实数据集成 + 距离审查 Agent。

## 图结构

```
START → search_attractions ─┬─→ daily_planner → review_agent ─→ hotel_food → final_planner → END
                            │              ↑                      (mttravel)
                            │              └── REVISE (≤2轮) ────┘
                            │
                            └─→ query_weather ──────────────────────────────────────────┘
                                 (并行)
```

## 6 个节点

| 节点 | 类型 | 工具 | 职责 |
|------|------|------|------|
| search_attractions | create_agent | maps_text_search | 搜城市景点 |
| query_weather | create_agent | maps_weather | 并行查天气 |
| daily_planner | model.invoke + 程序调路线 | 路线 MCP 工具 | LLM 分组 + 批量路线 |
| review_agent | create_agent | calculate_distance + 路线工具 | 审查景点距离合理性 |
| hotel_food | mttravel CLI 子进程 | @meituan-travel/travel-cli | 美团真实酒店+餐饮 |
| final_planner | model.invoke | 无 | 整合 JSON 输出 |

## review_agent 详细设计

### calculate_distance tool
- 实现: Haversine 公式, 纯 Python, 无外部 API 依赖
- 输入: lat1, lon1, lat2, lon2 (float)
- 输出: "X.XX公里"

### 审查逻辑
- 相邻景点 < 5km → 合理
- 5-15km → 需注意
- > 15km → 不合理, 返回 REVISE

### 条件边 (should_revise)
- review_result 包含 "PASS" → hotel_food
- review_round >= 2 → hotel_food (强制放行)
- 否则 → daily_planner (带回修改意见)

### 状态新增
- review_result: str
- review_round: int

## hotel_food 详细设计

### 依赖
- 前置: `npm i -g @meituan-travel/travel-cli`
- Token: `~/.config/meituan-travel/config.json`
- 调用: `subprocess.run("mttravel ...", capture_output=True)`

### 搜索策略
- 酒店: 当天最后一个景点附近
- 餐饮: 当天第一个/第二个景点附近的本地特色餐厅
- 每天约 3 次 mttravel 调用

### 输出解析
- 提取价格、评分、图片 URL
- 评分加注"美团真实评分"
- 价格原样保留

## TripState (最终版)

```python
class TripState(TypedDict):
    model: Any
    tools: list
    request: TripRequest
    attractions_result: str
    weather_result: str
    daily_plans: list
    review_result: str
    review_round: int
    hotel_food_result: str
    trip_plan: TripPlan
    error: str
```

## 删除的旧组件
- search_hotels_node
- plan_routes_node
- generate_plan_node
- _build_planner_prompt

## 新增组件
- daily_planner_node
- review_agent_node + calculate_distance tool
- hotel_food_node (mttravel CLI)
- final_planner_node
