# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## 项目概述

基于 LangChain + LangGraph 的智能旅行规划助手，集成高德地图 MCP 服务和美团酒旅数据。后端 FastAPI，前端 Vue3 + TypeScript + Ant Design Vue。

> **注意：** README.md 提到 "HelloAgents 框架 / SimpleAgent"，但实际实现已全面迁移至 LangChain `create_agent` + LangGraph `StateGraph`。以本文件和源码为准。

## 常用命令

### 后端

```bash
cd backend
pip install -r requirements.txt          # 安装依赖
python run.py                            # 启动 FastAPI (uvicorn --reload, localhost:8000)
```

### 高德地图 MCP（官方云端，无需本地启动）

高德官方 MCP Server 托管在 `https://mcp.amap.com/mcp`，API Key 拼在 URL 查询参数中即可直接连接，不需要本地启动任何额外进程。

### 美团酒旅 CLI（可选，用于获取真实酒店/餐饮/门票数据）

```bash
npm i -g @meituan-travel/travel-cli      # 首次安装
mttravel 北京 "故宫附近的酒店"            # 测试调用
```
Token 配置流程见 `meituan-travel/SKILL.md`。CLI 从 `~/.config/meituan-travel/config.json` 读取 key。

### 前端

```bash
cd frontend
npm install                              # 安装依赖
npm run dev                              # Vite 开发服务器 (localhost:5173)
npm run build                            # 类型检查 + 生产构建
```

### 测试

分层测试体系：单元测试用 pytest，集成测试需 mock 环境，e2e 脚本保留原有方式。

```bash
cd backend
pip install pytest pytest-asyncio          # 安装测试依赖
python -m pytest tests/unit/ -v            # 单元测试 (纯函数, 无需外部服务)
python -m pytest tests/ -v -m unit         # 仅跑单元测试标记
```

原有独立脚本 (保留兼容)：
```bash
cd backend
python test_api.py                         # API 基本连通性测试
python test_e2e.py                         # 端到端测试（需先启动后端）
python test_mcp3.py                        # MCP 工具连通性测试 (streamable-http 模式)
python test_unsplash.py                    # Unsplash 图片搜索测试
```

测试文件结构：
```
backend/tests/
├── conftest.py                  # 共享 fixtures
├── unit/
│   ├── test_haversine.py        # Haversine 距离计算 (8 个用例)
│   ├── test_parse_json.py       # JSON 三层 fallback 解析 (11 个用例)
│   ├── test_extract_route.py    # 路线摘要提取 (8 个用例)
│   └── test_validate_command.py # 命令白名单校验 (7 个用例)
├── integration/
│   └── test_graph_topology.py   # 图编译 + 拓扑验证 (需 LLM + MCP)
└── (原有 e2e 脚本保留在 backend/ 根目录)
```

### API 文档

启动后端后访问 `http://localhost:8000/docs` (Swagger) 或 `/redoc`。

## 架构概览

```
POST /api/trip/plan
  → api/routes/trip.py
    → get_trip_planner_graph()          异步单例, 注入 LLM + 工具
      → TripPlannerGraph.plan_trip()    构造初始 TripState
        → await graph.ainvoke(state)    LangGraph 执行 9 节点流水线

10 节点 StateGraph 流水线 (含 checkpoint + interrupt):
  START
    └→ recall_plan        召回历史偏好 + 审查教训 (MemoryService) ─┐
       recall_hotel       召回酒店/餐饮评分 (MemoryService) ──────┤
       search_attractions  ReAct Agent + maps_text_search ────────┤ 四节点并行
       query_weather       ReAct Agent + maps_weather ────────────┘
    └→ daily_planner       LLM 纯文本分天分组                      ← 部分汇聚
       → [⏸ 人工审核]      可在 UI 中确认/调整分天方案               ← interrupt_before
       → review_agent      calculate_distance 审查景点距离合理性
          ├─ PASS ─→ route_calculator   程序批量算路线 (高德 direction API)
          └─ REVISE → daily_planner      返回重新分天 (最多 1 轮)
       → hotel_food        并发调用 mttravel CLI 获取酒店/餐饮/门票 (asyncio.gather)
       → final_planner     LLM 整合所有信息 → JSON → TripPlan
       → memory            保存行程 + 记录已去景点 + 审查教训 (SQLite)
  → END
```

### 图边路由（条件分支）

唯一条件边在 `review_agent` 之后，通过 `should_revise()` 判定：
- 输出含 `PASS` 或 review_round >= 2 → `route_calculator`
- 输出含 `REVISE` 且 review_round < 2 → 回到 `daily_planner` 重新分天

### Checkpoint 与人工审核

图编译时传入 `checkpointer=MemorySaver()` 和 `interrupt_before=["review_agent"]`：
- 每个 super-step 的状态自动保存到内存 checkpoint
- 分天完成后自动暂停，等待人工确认
- 通过 `plan_trip_resume(thread_id, approved, adjustments)` 恢复执行
- `review_log: Annotated[list[str], add]` 字段用 Annotated reducer 自动累积审查日志

### 核心组件

| 组件 | 实现 | 位置 |
|------|------|------|
| LLM | `ChatDeepSeek` (langchain-deepseek) | `services/llm_service.py` |
| MCP 工具 | `MultiServerMCPClient` → 高德官方云端 `mcp.amap.com` (15 个工具) | `services/amap_service.py` |
| 工具重试 | 错误分类 + 分级策略 + 兜底降级 (retry_service) | `services/retry_service.py` |
| Agent 编排 | `StateGraph` 9 节点流水线 | `agents/trip_planner_agent.py` |
| 状态定义 | `TripState` (纯业务数据, model/tools 通过 config 注入) | `agents/trip_state.py` |
| 图片搜索 | Unsplash API (httpx 异步) | `services/unsplash_service.py` |
| 记忆持久化 | SQLite 6 表 (含 plan_events) | `services/memory_service.py` |
| TTL 内存缓存 | 景点搜索/天气/路线三级缓存 | `services/cache_service.py` |
| 美团数据 | `mttravel` CLI 子进程调用 | `trip_planner_agent.py:_run_mttravel()` |
| 距离计算 | Haversine 公式自定义工具 | `agents/tools.py` |

### 10 个节点函数

| 节点 | 类型 | 工具 | 说明 |
|------|------|------|------|
| `recall_plan_node` | 读 SQLite | 无 | 召回历史偏好 + 审查教训 (注入 daily_planner) |
| `recall_hotel_node` | 读 SQLite | 无 | 召回酒店/餐饮评分 (注入 hotel_food) |
| `search_attractions_node` | `create_agent` ReAct | `maps_text_search` | 搜索景点 |
| `query_weather_node` | `create_agent` ReAct | `maps_weather` | 查询天气 |
| `daily_planner_node` | `model.ainvoke()` 直接调用 | 无 | 分天分组景点 (每天 2-3 个), 含历史约束 |
| `review_agent_node` | 纯程序逻辑 (Haversine) | `calculate_distance` | 审查相邻景点距离合理性, 写入 review_log |
| `route_calculator_node` | 程序批量调用 | `maps_direction_*` | 根据偏好选择路线工具, 提取方式/距离/耗时 |
| `hotel_food_node` | `asyncio.gather` 并发 | `mttravel` CLI | 酒店 + 早中晚餐 + 门票价格 |
| `final_planner_node` | `model.ainvoke()` 直接调用 | 无 | 整合所有信息 → JSON → `TripPlan` |
| `memory_node` | 写 SQLite | 无 | 保存行程 + 记录已去景点 + 审查教训 |

### 数据流 & 错误处理

1. `POST /api/trip/plan` → `TripRequest` (Pydantic)
2. `get_trip_planner_graph()` 异步单例初始化 LLM + MCP 工具 + 构建图
3. `TripPlannerGraph.plan_trip()` 构造初始 `TripState` (纯业务数据) + `RunnableConfig` (含 model/tools/thread_id)
4. `graph.ainvoke(initial_state, config)` → LangGraph 执行 → 返回 `final_state` (每步自动 checkpoint 到 MemorySaver)
5. 从 `final_state["trip_plan"]` 提取结果，`None` 时抛出 `RuntimeError`
6. `final_planner_node` 和 `daily_planner_node` 均使用三层 fallback 解析 LLM JSON：```json → ``` → 裸对象/数组

## 记忆系统 (MemoryService)

SQLite 数据库 (`backend/data/memory.db`)，6 张表：

| 表 | 用途 | 注入目标 |
|------|------|------|
| `visited_attractions` | 已去过景点 (city + name UNIQUE) | `daily_planner` (过滤/随机保留) |
| `hotel_ratings` | 酒店评分 0-10, 含 context_attraction | `hotel_food` (优先推荐高分, 避免低分) |
| `restaurant_ratings` | 餐饮评分 0-10 | `hotel_food` (同上) |
| `review_lessons` | 审查驳回记录 (pattern + reason) | `daily_planner` (审查教训上下文) |
| `trip_history` | 完整行程 JSON + status | 历史查询 API |
| `plan_events` | 规划事件 (started/completed/failed/timeout) | 质量统计 |

评分分层: 0-5 low (避免), 6-8 normal (可选), 9-10 high (优先)。

## API 路由

| 端点 | 文件 | 说明 |
|------|------|------|
| `POST /api/trip/plan` | `routes/trip.py` | 核心：生成旅行计划 |
| `POST /api/trip/plan/stream` | `routes/trip.py` | SSE 流式：推送节点进度 + 最终结果 |
| `POST /api/trip/feedback` | `routes/trip.py` | 提交酒店/餐厅评分反馈 |
| `GET /api/trip/history` | `routes/trip.py` | 获取历史行程 (支持 city/status 筛选) |
| `GET /api/trip/stats` | `routes/trip.py` | 规划质量统计 (完成率/评分/驳回率) |
| `GET /api/trip/health` | `routes/trip.py` | 旅行服务健康检查 |
| `GET /api/map/poi` | `routes/map.py` | 关键词搜索 POI |
| `GET /api/map/weather` | `routes/map.py` | 查询城市天气 |
| `POST /api/map/route` | `routes/map.py` | 路线规划 |
| `GET /api/map/health` | `routes/map.py` | 地图服务健康检查 |
| `GET /api/poi/detail/{id}` | `routes/poi.py` | POI 详情 |
| `GET /api/poi/search` | `routes/poi.py` | POI 搜索 |
| `GET /api/poi/photo` | `routes/poi.py` | 景点图片 (Unsplash) |

## 前端路由

| 路由 | 组件 | 说明 |
|------|------|------|
| `/` | `Home.vue` | 表单页：城市、日期、偏好、额外要求、已去景点处理 |
| `/result` | `Result.vue` | 结果页：每日行程、景点、酒店、餐饮、预算、天气；支持导出 PDF |
| `/history` | `History.vue` | 历史行程列表 + 评分反馈 |

表单数据流: `Home.vue` → `POST /api/trip/plan/stream` (SSE 流式) → 实时进度 → 完成 → localStorage → `Result.vue`
反馈数据流: `History.vue` → `POST /api/trip/feedback` → MemoryService

## 环境变量

后端 `backend/.env`:
- `LLM_API_KEY` — 必填，DeepSeek API Key（也检查 `OPENAI_API_KEY` 作为回退）
- `LLM_MODEL_ID` — 可选，默认 `deepseek-chat`
- `LLM_BASE_URL` — 可选，`ChatDeepSeek` 默认官方地址
- `AMAP_API_KEY` — 必填，高德地图 Web 服务 API Key（自动拼入 MCP 云端 URL 作为 `?key=` 参数）
- `UNSPLASH_ACCESS_KEY` — 可选，Unsplash 景点图片搜索

前端 `frontend/.env`:
- `VITE_API_BASE_URL` — 后端 API 地址 (默认 `http://localhost:8000`)

## 系统参数 (config.py)

| 参数 | 默认值 | 说明 |
|------|--------|------|
| `node_timeout_seconds` | 120 | 单节点超时 (秒) |
| `request_timeout_seconds` | 300 | 单请求整体超时 (秒) |
| `rate_limit_requests` | 10 | 每窗口最大请求数 |
| `rate_limit_window_seconds` | 60 | 速率限制窗口 (秒) |
| `max_concurrent_requests` | 5 | 最大并发请求数 |
| `circuit_breaker_failures` | 5 | 熔断器连续失败阈值 |
| `circuit_breaker_window` | 300 | 熔断器恢复窗口 (秒) |

`validate_config()` 在启动时检查必填项；`AMAP_API_KEY` 缺失会抛错，`LLM_API_KEY` 缺失仅警告。

## 单例模式

| 函数 | 位置 | 类型 | 特点 |
|------|------|------|------|
| `get_llm()` | `llm_service.py` | 同步 | `ChatDeepSeek` 实例 |
| `get_amap_tools()` | `amap_service.py` | 异步 | MCP 工具列表, streamable-http |
| `get_amap_service()` | `amap_service.py` | 异步 | 封装工具名映射 + 调用 |
| `get_trip_planner_graph()` | `trip_planner_agent.py` | 异步 | 初始化 LLM + 工具 + 构建 9 节点图 |
| `get_unsplash_service()` | `unsplash_service.py` | 同步 | Unsplash HTTP 客户端 |
| `get_memory_service()` | `memory_service.py` | 异步 | SQLite 连接 + 建表 |

## 注意事项

- **根目录 `pyproject.toml` 和 `uv.lock` 为占位文件**，项目实际使用 `backend/requirements.txt` + pip 管理 Python 依赖
- **`AmapService` 类仅被 API 路由层使用** (`routes/map.py`)，Agent 流水线内部直接使用 `state["tools"]` 调用 MCP 工具
- **所有 MCP 工具调用和 LLM 调用均为异步** (`async def` + `await`)，以配合 FastAPI 事件循环，避免阻塞
- `TripState` 中的 `model` 和 `tools` 字段是由 `plan_trip()` 在构造初始状态时注入的运行时依赖
- `hotel_food_node` 中 `asyncio.gather` 并发调用多个 `_run_mttravel`，每个通过 `asyncio.to_thread` 包装同步子进程调用，避免阻塞事件循环
- `review_agent_node` 最多执行 1 轮驳回（`review_round >= 1` 时强制 `PASS`），防止无限循环
- Unsplash 对中文景点搜索质量有限，搜不到时 `get_attraction_photo` 返回 `null`，前端显示渐变色 SVG 占位图
- `mttravel` CLI 需要单独全局安装且配置 Token，未安装/未配置时 `hotel_food_node` 中对应查询返回失败信息但不阻断流水线
- `_run_mttravel` 超时 120 秒，`subprocess.run` 同步阻塞，通过 `asyncio.to_thread` 释放事件循环
- 前端进度条通过 `POST /api/trip/plan/stream` SSE 端点获取真实节点执行进度（基于 LangGraph `astream_events`），使用 fetch + ReadableStream 实现 POST 方式的 SSE（EventSource 仅支持 GET）
- 三级 TTL 内存缓存 (`services/cache_service.py`)：景点搜索按 `城市+偏好` 缓存 24h，天气按 `城市` 缓存 2h，路线按 `起止地址+交通方式` 缓存 24h。同一城市连续规划时大幅降低 MCP 调用成本。缓存命中率可通过 `GET /api/trip/health` 查看
- 工具调用智能重试 (`services/retry_service.py`)：MCP 工具自动包装 `wrap_tool_with_retry`，错误分 5 类（network/server/rate_limit/parameter/auth），各自有针对性重试策略（指数退避/固定间隔/不重试），最多 3 次，全部失败后返回结构化兜底消息供 Agent 解读

## 关键依赖

- `langchain>=1.3.0` — Agent 框架（`create_agent`）
- `langgraph>=1.2.0` — 图执行引擎（`StateGraph`）
- `langchain-deepseek>=1.0.0` — DeepSeek 适配器（`ChatDeepSeek`）
- `langchain-mcp-adapters>=0.2.0` — MCP → LangChain Tool 桥接
- `fastmcp>=2.0.0` — MCP 客户端传输层
