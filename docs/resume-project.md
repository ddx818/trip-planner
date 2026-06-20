智旅通 Agent 是面向 ToC 用户的智能旅行规划系统，基于 LangChain + LangGraph 多智能体协作架构，集成高德地图 MCP 服务与美团旅行数据，实现景点搜索、路线规划、酒店餐饮推荐、预算核算与行程生成的全链路闭环；支持多角色 Agent 辩论式协作与记忆持久化，输出带真实价格数据的个性化旅行计划。

技术栈：FastAPI、LangChain、LangGraph、DeepSeek、MCP 协议、Vue 3、Ant Design Vue、高德地图 API、美团旅行 CLI



负责多智能体协作图编排，基于 LangGraph StateGraph 设计 6 节点有向图，包含需求分析、行程规划、距离审查、酒店餐饮搜索、预算审计、最终整合六个 Agent，通过 TypedDict 状态在节点间流转实现增量更新，前三个搜索节点以并行 fan-out 模式执行以避免无数据依赖的串行阻塞，审查节点通过条件边实现最多 2 轮的"审查-修改-再审"闭环，保障行程合理性。



设计 MCP 工具集成层，基于 langchain-mcp-adapters 的 MultiServerMCPClient 以 streamable-http 传输模式连接高德地图 MCP Server，将 16 个地图工具（POI 搜索、天气查询、步行/驾车/公交路线规划、地理编码）自动转换为 LangChain BaseTool，配合 create_agent 按需分配给各 ReAct Agent 节点，实现工具调用的精准授权与并行安全。



封装美团旅行 CLI 数据补充管道，通过 subprocess 调用 mttravel 命令行工具获取真实酒店房价、景点门票与餐饮人均数据，解析返回文本提取价格、评分、图片 URL 等结构化字段，注入最终规划节点实现预算的逐项核算，解决了纯 LLM 编造价格的可靠性问题。



开发可计算审查工具，基于 Haversine 公式封装 calculate_distance LangChain Tool，对行程规划节点产出的每日景点序列进行相邻距离核验（<5km 放行 / 5-15km 警示 / >15km 驳回），用确定性算法替代 LLM 主观判断，消除"上午故宫下午长城"类不合理排程。



设计单例工厂模式管理 LLM 实例（ChatDeepSeek）、MCP 工具列表、AmapService 服务与 UnsplashService 图片服务，所有模块通过模块级懒加载 + async get_xxx() 函数实现异步安全初始化；配置层基于 pydantic-settings + python-dotenv 实现环境变量统一管理，支持 LLM 与地图服务独立配置。
