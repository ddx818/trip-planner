# 旅行规划图架构 v2 设计文档

## 目标

将当前混杂的 Agent 编排重构为合理的串行+并行混合架构，使酒店和餐饮搜索能基于已规划的景点位置，而非城市级关键词。

## 图结构

```
                              ┌─ query_weather ──────────────┐
                              │ (并行, 只读 city)            │
START → search_attractions ───┤                              ├→ final_planner → END
                              │                              │
                              └─ daily_planner → hotel_food ─┘
                                   (分天+路线)    (酒店+餐饮)
```

## 5 个节点

| 节点 | 类型 | 工具 | 输入 | 输出 |
|------|------|------|------|------|
| search_attractions | create_agent ReAct | maps_text_search | request.city | attractions_result: str |
| query_weather | create_agent ReAct | maps_weather | request.city | weather_result: str |
| daily_planner | model.invoke + 程序调MCP | 路线工具(程序直接调) | attractions_result | daily_plans: list[DayPlan] |
| hotel_food | create_agent ReAct | maps_text_search, maps_around_search | daily_plans | hotel_food_result: str |
| final_planner | model.invoke | 无 | 前四个节点全部输出 | trip_plan: TripPlan |

## 数据流

1. **search_attractions**: ReAct Agent 搜城市景点 → 文本
2. **query_weather**: 并行执行，ReAct Agent 查天气 → 文本
3. **daily_planner**: LLM 按天分组景点(2-3个/天)，程序直接调路线 MCP 工具为相邻景点算路线，提取关键字段 → list[DayPlan]（有景点+路线，无酒店+餐饮）
4. **hotel_food**: ReAct Agent，按精准模式搜酒店(当天最后景点附近)和餐饮(前两个景点附近) → 文本
5. **final_planner**: model.invoke 整合 → JSON → TripPlan（含 fallback）

## TripState 变更

- 新增: daily_plans: list
- 新增: hotel_food_result: str
- 删除: hotels_result: str (功能并入 hotel_food_result)
- 保留: attractions_result, weather_result, trip_plan, error, model, tools, request

## 删除的旧组件

- search_hotels_node → 功能并入 hotel_food_node
- plan_routes_node → 功能并入 daily_planner_node
- generate_plan_node → 功能并入 final_planner_node
- _build_planner_prompt → 重构到 final_planner_node

## 新增组件

- daily_planner_node: LLM 分天 + 程序批量路线
- hotel_food_node: 按景点精准搜酒店+餐饮
- final_planner_node: 整合 JSON 输出

## 路线规划策略

方案 B: LLM 只做分天分组，路线由 Python 直接调 MCP 工具，提取 distance/duration 关键字段，避免路线 JSON 全量灌入 LLM 上下文。

## hotel_food 精准模式

- 酒店: 搜当天最后一个景点附近(用 maps_around_search)
- 早餐: 搜当天第一个景点附近
- 午餐: 搜当天第二个景点附近(如有)
- 晚餐: 搜当天最后一个景点附近

## 错误处理

- daily_planner 分天失败 → LLM 重试 + fallback 按顺序分天
- 路线工具调用失败 → route_from_previous 留空
- hotel_food 搜不到 → 空文本，final_planner 用 LLM 知识补充
- final_planner JSON 解析失败 → _create_fallback_plan
