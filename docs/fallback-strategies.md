# 项目兜底策略总览

本文档汇总了 HelloAgents 智能旅行助手中所有组件的兜底策略、错误处理机制和容错设计，帮助开发者快速了解每个组件有哪些保护、哪些情况会触发兜底、哪些地方还需要加固。

---

## 一、Agent 流水线层 (`trip_planner_agent.py`)

### 已有策略

| 节点/函数 | 策略 | 说明 |
|-----------|------|------|
| `recall_node` | try/except 包裹 | 记忆召回失败时返回空字符串 `""`，不阻断后续流程 |
| `daily_planner_node` | 三层 JSON fallback 解析 | ` ```json ` → ``` ` ``` ` → 裸 `[` 找起止，全部失败后调用 `_simple_split_by_day()` 简单分天 |
| `route_calculator_node` | per-call try/except | 每条路线计算独立 try/except，失败后尝试 `fallback_chain` 中的备用工具（如驾车失败降级到步行） |
| `route_calculator_node_concurrent` | per-task try/except (并发版) | 与串行版相同逻辑，通过 `asyncio.gather` 并发，单条失败不影响其他 |
| `hotel_food_node` | per-goal try/except | 每个 mttravel 查询通过 `_run_one` 包装 try/except，失败返回 `"查询失败"` 而不阻断 |
| `hotel_food_agent_node` | Agent + `run_command` 工具内置异常处理 | `run_command` 工具内部捕获 `TimeoutExpired`、`FileNotFoundError` 和通用 Exception |
| `final_planner_node` | 三层 JSON fallback + `_create_fallback_plan` | JSON 解析失败时使用兜底计划生成器，优先复用已有 `daily_plans` 数据 |
| `memory_node` | try/except 包裹 | 保存失败时仅打印日志，不抛出异常 |
| `_create_fallback_plan` | 兜底计划生成 | 当 `trip_plan` 为 `None` 时，基于 `daily_plans`（如可用）构造基本行程，否则生成占位景点 |
| `_simple_split_by_day` | 文本行简单拆分 | `daily_planner` JSON 解析失败时最后防线，按行数等分到各天 |
| `plan_trip` (TripPlannerGraph) | `trip_plan=None` 二次兜底 | 图执行结束后再次检查 `trip_plan`，为 `None` 则调用 `_create_fallback_plan` |
| `_extract_route_summary` | 多层解析 + 最终截断 | 尝试 JSON 解析 → `ast.literal_eval` MCP ContentBlock → 原始文本截断到 100 字符 |
| `should_revise` | 轮次守卫 | `review_round >= 2` 或 `PASS` 时强制路由到 `route_calculator`，防止无限循环 |
| `review_agent_node` | 轮次守卫 | `review_round >= 1` 时直接返回 `PASS`，不调用 LLM（实际最多 1 轮驳回） |
| `_to_num` | 类型安全转换 | 高德 API 可能返回字符串数字，统一转为 `int/float`，失败返回 `0` |

### 2026-05-20 修复：已全部加保护

> 以下节点在本次修复中均已添加 try/except 保护。现在所有 Agent/LLM 调用都有异常处理，单个节点失败不会导致整个流水线崩溃。

| 节点 | 修复后状态 | 失败行为 |
|------|----------|----------|
| `search_attractions_node` | **✅ try/except** + recursion_limit=10 | 返回空结果 + error 信息，不阻断 |
| `query_weather_node` | **✅ try/except** + recursion_limit=5 | 返回空结果 + error 信息，不阻断 |
| `daily_planner_node` | **✅ model.ainvoke try/except** | LLM 失败走 `_simple_split_by_day()` 兜底 |
| `review_agent_node` | **✅ try/except** + recursion_limit=10 | 审查失败自动返回 PASS 放行 |
| `hotel_food_agent_node` | **✅ try/except** + recursion_limit=20 | 返回空结果，不阻断 |
| `final_planner_node` | **✅ model.ainvoke try/except** | LLM 失败走 `_create_fallback_plan()` 兜底 |
| `plan_trip` (图入口) | **✅ 整体 try/except** | 图执行失败走 `_create_fallback_plan()` |
| `route_calculator_node` | **✅ 失败计数 + error flag** | 全部路线失败时 state 标记 error |
| `memory_node` | **✅ 增强日志** | 失败时写 `memory_errors.log` 文件 |

### 流水线容错能力（修复后）

```
任一节点失败 → 节点内 try/except 捕获 → 返回 error 字段 + 空数据/兜底数据
                                              ↓
                                    下游节点继续执行（有兜底数据）
                                              ↓
                                   plan_trip 最终检查 trip_plan
                                        ├─ 有值 → 正常返回
                                        └─ None → _create_fallback_plan()
```

**关键保障**: 现在即使 `search_attractions` 和 `query_weather` 同时失败，`daily_planner` 仍有 `_simple_split_by_day` 兜底，`final_planner` 有 `_create_fallback_plan` 兜底，用户至少能拿到一个基本可用的行程。

---

## 二、服务层

### `amap_service.py`

| 策略 | 说明 |
|------|------|
| `get_amap_tools()` 初始化 try/except | MCP 连接失败时抛出 `RuntimeError`，带明确的排查指引（检查端口 8765） |
| `AmapService` 全部 5 个方法 try/except | `search_poi/get_weather/plan_route/geocode/get_poi_detail` 调用失败返回错误字符串而非抛异常 |
| `AmapService._get_tool()` | 工具未找到时抛出 `ValueError`，附带可用工具列表 |
| 单例模式 + 全局缓存 | `_amap_tools` 和 `_amap_service` 各只初始化一次，避免重复连接 |

### `llm_service.py`

| 策略 | 说明 |
|------|------|
| 构造前 API key 空值检查 | `LLM_API_KEY` 为空时立即抛出明确错误，避免延迟失败 |
| ChatDeepSeek 构造 try/except | 构造失败时打印排查指引（检查 key 和 model 配置） |
| 单例模式 | `_llm_instance` 只初始化一次 |
| 环境变量 fallback | `LLM_MODEL_ID` 未设置时默认 `deepseek-chat` |

### `memory_service.py`

| 策略 | 说明 |
|------|------|
| WAL 模式 + busy_timeout | `PRAGMA journal_mode=WAL; PRAGMA busy_timeout=5000;` 提升并发性能 |
| `init_db()` try/except | 建表失败抛出明确错误 |
| `save_trip()` / `process_feedback()` try/except | 关键写操作有异常保护 |
| 数据库目录自动创建 | `db_dir.mkdir(parents=True, exist_ok=True)` |
| 幂等建表 | 所有表使用 `CREATE TABLE IF NOT EXISTS` |
| 幂等评分更新 | `upsert_*_rating()` 先查后 INSERT/UPDATE |

### `memory_service.py`

| 策略 | 说明 |
|------|------|
| `init_db()` 幂等建表 | 所有表使用 `CREATE TABLE IF NOT EXISTS` |
| 数据库目录自动创建 | `db_dir.mkdir(parents=True, exist_ok=True)` |
| `add_visited()` | 使用 `INSERT OR IGNORE` 防止重复记录 |
| `upsert_hotel_rating()` / `upsert_restaurant_rating()` | 先查存在再决定 INSERT 或 UPDATE，保证幂等 |
| `recall_plan_context()` | 所有子查询内部处理空结果，始终返回字符串（可能为空） |
| `recall_hotel_context()` | 同上 |
| 所有数据库操作 | 使用 `sqlite3.connect` 自动提交 + `conn.close()`，无连接池 |
| **风险** | 无连接重试机制；数据库文件损坏时无自动恢复；高并发下 sqlite3 可能有锁冲突 |

### `unsplash_service.py`

| 策略 | 说明 |
|------|------|
| `search_photos()` try/except 全包裹 | 任何异常（网络、API 限流、key 无效）都返回空列表 `[]` |
| `get_photo_url()` | 依赖 `search_photos` 的保护，无结果时返回 `None` |
| HTTP 超时 | `httpx.AsyncClient` 设置 `timeout=10` 秒 |

---

## 三、API 路由层

### `routes/trip.py`

| 端点 | 策略 |
|------|------|
| `POST /plan` | try/except 全包裹 → HTTP 500 + 详细错误信息 |
| `POST /feedback` | try/except 全包裹 → HTTP 500 |
| `GET /history` | try/except 全包裹 → HTTP 500 |
| `GET /health` | try/except 全包裹 → HTTP 503 (服务不可用) |

### `routes/map.py`

| 端点 | 策略 |
|------|------|
| `GET /poi` | try/except 全包裹 → HTTP 500 |
| `GET /weather` | try/except 全包裹 → HTTP 500 |
| `POST /route` | try/except 全包裹 → HTTP 500 |
| `GET /health` | try/except 全包裹 → HTTP 503 |

### `routes/poi.py`

| 端点 | 策略 |
|------|------|
| `GET /detail/{poi_id}` | try/except 全包裹 → HTTP 500 |
| `GET /search` | try/except 全包裹 → HTTP 500 |
| `GET /photo` | try/except 全包裹 → HTTP 500；内部多策略查询：先搜景点名 → 加 "china" 后缀 → 返回 `null` |

---

## 四、前端层

### `Home.vue`

| 策略 | 说明 |
|------|------|
| 日期校验 | 天数 <= 0 或 > 30 时清空 `end_date`，显示 warning |
| 提交前校验 | `start_date` 和 `end_date` 为空时显示 error 并提前返回 |
| `handleSubmit` try/catch/finally | catch 中显示用户友好的错误 message |
| 定时器清理 | `progressIntervalId` 用 `ref` 管理，`onUnmounted` 中清除；catch 和成功路径均 `clearInterval` + 置 null |
| API 超时 | `axios` 设置 `timeout: 120000`（2 分钟） |
| 响应拦截器 | 捕获网络错误，统一 `console.error` |

### `api.ts` (前端 HTTP 客户端)

| 策略 | 说明 |
|------|------|
| `generateTripPlan()` try/catch | 异常时提取 `response.data.detail` → `error.message` → 兜底字符串 |
| 请求/响应拦截器 | 日志记录，不改变数据流 |

---

## 五、工具层 (`tools.py`)

| 工具 | 策略 |
|------|------|
| `calculate_distance` | 纯数学计算（Haversine 公式），无外部依赖，无 I/O，天然无失败 |
| `run_command` | `subprocess.TimeoutExpired` → 返回 `"命令执行超时 (120秒)"`；`FileNotFoundError` → 返回 `"命令未找到: xxx"`；通用 Exception → 返回 `"命令执行异常: xxx"`；`returncode != 0` → 返回 stderr 前 500 字符 |

---

## 六、兜底策略失效模式分析

### 6.1 静默失败风险点

| 位置 | 风险 | 影响 |
|------|------|------|
| `search_attractions_node` 工具调用失败 | `create_agent` ReAct Agent 内工具调用失败可能返回空结果或异常 | LLM 在 `daily_planner_node` 拿到空文本，触发 `_simple_split_by_day`，生成低质量行程 |
| `query_weather_node` 工具调用失败 | 同上 | 最终计划无天气信息 |
| `hotel_food_node` 单个查询失败 | 被 `_run_one` try/except 吞掉，返回 `"查询失败"` | 最终计划中缺少部分酒店/餐饮数据，但不影响主流程 |
| `route_calculator_node` 所有路线计算全失败 | 每条路线 fallback_chain 都失败后无标记 | 最终计划中 `route_from_previous` 字段为空，DayPlan 列表本身不受影响 |
| `recall_node` 召回失败 | 返回空字符串 | 历史偏好、审查教训、已去景点均不注入，可能导致重复推荐 |
| `memory_node` 保存失败 | 仅打印日志 | 行程不保存到历史记录，已去景点不记录，用户无法查看历史行程 |
| Unsplash 搜图失败 | 返回 `null` | 前端显示渐变色 SVG 占位图 |

### 6.2 级联崩溃风险点

| 场景 | 触发节点 | 波及范围 |
|------|----------|----------|
| `search_attractions_node` 抛未捕获异常 | `create_agent` / `tools.ainvoke` / `model.ainvoke` | 整个图终止，`query_weather` → `daily_planner` → ... → `memory` 全部停摆 |
| `query_weather_node` 抛未捕获异常 | 同上 | 同上 |
| `daily_planner_node` 的 `model.ainvoke` 抛异常 | LLM API 超时/限流/认证失败 | JSON fallback 层无法触发（因为异常在 `model.ainvoke` 阶段就抛出了），图终止 |
| `final_planner_node` 的 `model.ainvoke` 抛异常 | LLM API 超时/限流/认证失败 | 同上，兜底计划 `_create_fallback_plan` 无法触发 |
| `plan_trip` → `graph.ainvoke` 整体异常 | 任何节点未捕获异常 | 外层 `POST /plan` 的 try/except 捕获，返回 HTTP 500，用户一无所获 |

### 6.3 数据丢失风险点

| 场景 | 丢失的数据 | 严重程度 |
|------|-----------|----------|
| `memory_node` 异常 | 完整行程 JSON + 已去景点记录 + 审查教训 | **高** — 用户无法查看历史行程，评分系统中断 |
| `memory_node` 正常但 sqlite3 写入失败 | 同上 | **高** — 静默丢失，无报错 |
| `route_calculator_node` 部分失败 | 部分景点的 `route_from_previous` | **低** — 不影响行程主体 |
| `hotel_food_node` 部分失败 | 部分酒店/餐饮/门票数据 | **中** — 影响预算计算和推荐质量 |

---

## 七、待改进项

### 7.1 高优先级

- [ ] **`search_attractions_node` 加 try/except**：捕获异常后返回空 `attractions_result`，让 `daily_planner` 走兜底路线
- [ ] **`query_weather_node` 加 try/except**：同上，返回空 `weather_result`
- [ ] **`daily_planner_node` 的 `model.ainvoke` 加 try/except**：LLM 调用失败后直接走 `_simple_split_by_day`
- [ ] **`final_planner_node` 的 `model.ainvoke` 加 try/except**：LLM 调用失败后直接走 `_create_fallback_plan`
- [ ] **`plan_trip` 的 `graph.ainvoke` 加 try/except**：图执行中断时调用 `_create_fallback_plan` 而非直接抛 500
- [ ] **`create_agent` 设置 `max_iterations`**：防止 Agent 无限循环，建议 `search_attractions_node` 限制 5 轮，`review_agent_node` 限制 3 轮

### 7.2 中优先级

- [ ] **`route_calculator_node` 全失败路径加 error flag**：当所有路线计算都失败时，在 state 中标记 `route_calc_error: true`，供 `final_planner` 感知
- [ ] **`memory_node` 加详细错误日志**：当前只 `print(f"保存失败: {e}")`，应记录完整的异常堆栈和数据摘要
- [ ] **`memory_service.py` 加连接重试**：sqlite3 在高并发下可能遇到 `database is locked`，应加 2-3 次重试
- [ ] **前端 `handleSubmit` 加组件卸载状态检查**：在异步请求返回时检查组件是否已卸载，避免 `router.push` 到已卸载组件

### 7.3 低优先级

- [ ] **`amap_service.py` 加工具调用重试**：网络波动时单次失败即抛异常，可加 1 次重试
- [ ] **`_create_fallback_plan` 改进**：当前为完全静态的占位内容（如坐标硬编码 `116.4 + i*0.01`），可尝试使用城市坐标作为基准
- [ ] **前端 Result.vue 加 sessionStorage 读取失败兜底**：用户直接刷新 `/result` 页面时，sessionStorage 可能已清空
- [ ] **`unsplash_service.py` 加请求重试**：429 限流时可等待后重试

---

## 附录：兜底策略决策流程图

```
用户 POST /api/trip/plan
  │
  ├─ API 路由层 try/except ────── 异常 → HTTP 500
  │
  └─ TripPlannerGraph.plan_trip()
       │
       ├─ graph.ainvoke(initial_state)
       │    │
       │    ├─ recall_node ──── try/except → 空上下文 (不阻断)
       │    │
       │    ├─ search_attractions_node ──── 无 try/except → 异常则图中断 ⚠️
       │    │
       │    ├─ query_weather_node ──── 无 try/except → 异常则图中断 ⚠️
       │    │
       │    ├─ daily_planner_node
       │    │    ├─ model.ainvoke ──── 无 try/except → 异常则图中断 ⚠️
       │    │    └─ JSON 解析 ──── 三层 fallback → _simple_split_by_day
       │    │
       │    ├─ review_agent_node
       │    │    ├─ review_round >= 1 → 直接 PASS (防止无限循环)
       │    │    └─ create_agent + calculate_distance → 无整体 try/except ⚠️
       │    │
       │    ├─ should_revise
       │    │    ├─ PASS 或 review_round >= 2 → route_calculator
       │    │    └─ REVISE → 回到 daily_planner (最多 1 轮)
       │    │
       │    ├─ route_calculator_node
       │    │    └─ 每条路线 per-call try/except + fallback_chain → 全部失败无标记
       │    │
       │    ├─ hotel_food_node
       │    │    └─ 每个查询 per-call try/except → 失败返回 "查询失败"
       │    │
       │    ├─ final_planner_node
       │    │    ├─ model.ainvoke ──── 无 try/except → 异常则图中断 ⚠️
       │    │    └─ JSON 解析 ──── 三层 fallback → _create_fallback_plan
       │    │
       │    └─ memory_node ──── try/except → 仅打印日志
       │
       └─ trip_plan is None → _create_fallback_plan (二次兜底)
```

> 标记 ⚠️ 的节点为当前无 try/except 保护的关键路径，建议优先加固。

---

*文档生成日期: 2026-05-20*
*适用范围: HelloAgents Trip Planner 全部源码*
