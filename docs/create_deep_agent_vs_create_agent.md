# create_deep_agent vs create_agent 源码级详细对比

> 源码版本：`deepagents==0.6.3`, `langchain==1.3.1`  
> 分析日期：2026-05-26

---

## 核心结论

**`create_deep_agent` 本质上就是 `create_agent`**，它在 `graph.py:765` 最后一行调用 `create_agent()`。两者的关系是：

```
create_deep_agent = 模型解析 + 默认系统提示词 + 11层内置中间件栈
                     + 子代理系统 + 文件系统后端 + 记忆/技能系统
                     + 权限控制 + Prompt缓存 + 自定义状态Schema
                     + create_agent()
```

---

## 一、函数签名对比

| 参数 | `create_agent` | `create_deep_agent` |
|------|---------------|---------------------|
| `model` | `str \| BaseChatModel` (必填) | `str \| BaseChatModel \| None` (None 已弃用) |
| `tools` | `Sequence[BaseTool \| Callable \| dict] \| None` | 同左 |
| `system_prompt` | `str \| SystemMessage \| None` | 同左 |
| `middleware` | `Sequence[AgentMiddleware]` | 同左 |
| `response_format` | `ResponseFormat \| type \| dict \| None` | 同左 |
| `state_schema` | `type[AgentState] \| None` | ❌ 不支持（内部固定为 `_DeepAgentState`） |
| `context_schema` | `type[ContextT] \| None` | 同左 |
| `checkpointer` | `Checkpointer \| None` | 同左 |
| `store` | `BaseStore \| None` | 同左 |
| `interrupt_before` | `list[str] \| None` | ❌ 不支持 |
| `interrupt_after` | `list[str] \| None` | ❌ 不支持 |
| `debug` | `bool` | 同左 |
| `name` | `str \| None` | 同左 |
| `cache` | `BaseCache \| None` | 同左 |
| `transformers` | `Sequence[Callable] \| None` | ❌ 不支持（内部固定） |
| `subagents` | ❌ | `Sequence[SubAgent \| CompiledSubAgent \| AsyncSubAgent] \| None` |
| `skills` | ❌ | `list[str] \| None` |
| `memory` | ❌ | `list[str] \| None` |
| `permissions` | ❌ | `list[FilesystemPermission] \| None` |
| `backend` | ❌ | `BackendProtocol \| BackendFactory \| None` |
| `interrupt_on` | ❌ | `dict[str, bool \| InterruptOnConfig] \| None` |

---

## 二、模型处理差异

| 维度 | `create_agent` | `create_deep_agent` |
|------|---------------|---------------------|
| 字符串模型处理 | `init_chat_model(model)` 直接初始化 | `resolve_model(model)` — 封装了额外逻辑 |
| 默认模型 | 无，必传 | `ChatAnthropic(model_name="claude-sonnet-4-6")` (已弃用) |
| **模型 Profile 系统** | 无 | `_harness_profile_for_model()` — 根据模型匹配 `HarnessProfile` |

### HarnessProfile 机制（deepagents 独有）

```python
# graph.py:498
_profile = _harness_profile_for_model(model, _model_spec)
```

Profile 决定以下行为：

| Profile 字段 | 作用 |
|-------------|------|
| `excluded_tools` | 对某些模型隐藏特定工具 |
| `excluded_middleware` | 对某些模型排除特定中间件 |
| `extra_middleware` | 对某些模型追加额外中间件 |
| `base_system_prompt` | 可完全替换默认 `BASE_AGENT_PROMPT` |
| `system_prompt_suffix` | 追加到提示词末尾（离对话最近，模型关注度最高） |
| `tool_description_overrides` | 重写工具描述文本 |
| `general_purpose_subagent` | 控制默认通用子代理的启用/禁用和自定义 |

---

## 三、State Schema 差异

### create_agent

```python
# factory.py:1038
base_state = state_schema if state_schema is not None else AgentState
# AgentState = TypedDict with: messages: list[AnyMessage]
```

默认只有 `messages` 一个字段。消息使用标准 `add_messages` reducer（`BinaryOperatorAggregate`）。

### create_deep_agent

```python
# graph.py:63-67
class _DeepAgentState(AgentState):
    messages: Required[Annotated[
        list[AnyMessage],
        DeltaChannel(_messages_delta_reducer, snapshot_frequency=50)
    ]]
```

| 维度 | `AgentState` (create_agent) | `_DeepAgentState` (deepagents) |
|------|---------------------------|-------------------------------|
| Checkpoint 增长 | O(N²) — 每次 checkpoint 存全部消息 | O(N) — DeltaChannel 只存增量 |
| 长对话内存 | 持续膨胀 | 每 50 个 snapshot 压缩一次完整快照 |
| `snapshot_frequency=50` | 不适用 | 每次更新写入增量，第 50 次写全量 |

---

## 四、图结构差异

### create_agent 的图结构

```
START → [before_agent middleware 链] → [before_model 中间件链] → model
                                                                     ↓
          ┌──────────────────────────────┐                            │
          │  model ←── tools ←── model   │  ← 循环 (条件边)           │
          └──────────────────────────────┘                            │
                                          ↓                           │
                                    [after_model 中间件链]            │
                                          ↓                           │
                                    [after_agent 中间件链] → END
```

**核心节点只有 2 个**：`model` + `tools`。中间件的钩子方法（`before_agent` / `before_model` / `after_model` / `after_agent`）被编译为独立的图节点，命名格式为 `{middleware_name}.{hook_name}`。

**条件边逻辑**（`factory.py:1718-1832`）：由三个内部函数决定路由：

| 函数 | 职责 |
|------|------|
| `_make_model_to_tools_edge` | 检查 `AIMessage.tool_calls`，有未处理的 tool_call → `tools`，否则 → 出口 |
| `_make_tools_to_model_edge` | 工具执行完成 → 回到 `model`；若 `return_direct=True` 或命中结构化输出工具 → 出口 |
| `_make_model_to_model_edge` | 无工具但有结构化输出时，在 model 循环直到产出 `structured_response` |

### create_deep_agent 的图结构

`deepagents` **不在自己的代码中构建图**，而是通过向 `create_agent` 传入一个**庞大的中间件列表**来间接构建图。中间件列表组装完成后传给 `create_agent`：

```python
# graph.py:765-778
return create_agent(
    model,
    system_prompt=final_system_prompt,
    tools=_tools,
    middleware=deepagent_middleware,     # ← 11+ 层中间件
    state_schema=_DeepAgentState,       # ← DeltaChannel Schema
    transformers=[_subagent_factory],   # ← 子代理转换器
).with_config({
    "recursion_limit": 9_999,           # ← 几乎无限循环
})
```

这意味着 `deepagents` 图的节点数 = **基础 2 个节点 + N × 中间件钩子节点**。以默认 11 层中间件计，会生成约 **20-30 个图节点**。

---

## 五、内置中间件栈对比

这是两者**最核心的差异**。

### create_agent

```python
middleware = ()  # 默认空，完全由用户控制
```

内置工具：**0 个**。

### create_deep_agent

中间件栈按以下**固定顺序**组装（`graph.py:672-731`）：

```
位置      中间件                           类型          作用
──────────────────────────────────────────────────────────────────
 1     TodoListMiddleware                内置          write_todos 任务规划
 2     SkillsMiddleware                  可选          加载 SKILL.md 技能
 3     FilesystemMiddleware              内置 (强制)   7个文件工具 + execute + 权限
 4     SubAgentMiddleware                条件           task 工具 (子代理委派)
 5     SummarizationMiddleware           内置          自动摘要/压缩长对话
 6     PatchToolCallsMiddleware          内置          修复畸形的 tool_call
 7     AsyncSubAgentMiddleware           条件          远程异步子代理
 8     [用户自定义 middleware]            可选          用户注入点
 9     Profile extra_middleware          条件          HarnessProfile 追加的中间件
10     ToolExclusionMiddleware           条件          排除 Profile 指定的工具
11     AnthropicPromptCachingMiddleware  内置 (无条件)  Prompt 缓存断点
12     MemoryMiddleware                  条件          加载 AGENTS.md 记忆文件
13     HumanInTheLoopMiddleware          条件          工具调用前人工审批
```

#### 为什么这样排序？

关键设计约束（来自源码注释）：

1. **Memory 放在 PromptCaching 之后**：因为 Memory 会修改 system_prompt，如果放在缓存前面会导致缓存失效
2. **Filesystem 放在最前面**：所有后续中间件（SubAgent、Summary、User middleware）都可以读写文件
3. **SubAgent 在 Summarization 之前**：子代理的上下文也需要被压缩
4. **用户 middleware 放在中间**：在基础中间件之后、Profile/ToolExclusion/PromptCaching 之前，既能利用基础能力又不被尾部的缓存/安全机制干扰
5. **HumanInTheLoop 放最后**：在所有其他中间件处理完之后才做审批拦截

#### 受保护的中间件

`FilesystemMiddleware` 和 `SubAgentMiddleware` 被标记为 `_REQUIRED_MIDDLEWARE`：

```python
# graph.py:187-191
_REQUIRED_MIDDLEWARE = (
    (FilesystemMiddleware, ()),
    (SubAgentMiddleware, ()),
)
```

用户无法通过 `HarnessProfile.excluded_middleware` 移除此二者——尝试移除会抛出 `ValueError`。

#### 各中间件详细机制

**TodoListMiddleware**（`langchain.agents.middleware.todo`）：

- 注入 `write_todos` 工具：接收 `list[dict]`，覆盖状态中的 `todos` 字段
- `after_model` 钩子：检测单轮是否有多个 `write_todos` 调用，若有则返回错误 ToolMessage（防止模型在一次响应中多次调用）
- `wrap_model_call` 钩子：将 `write_todos` 使用说明注入 system_prompt

**FilesystemMiddleware**（`deepagents.middleware.filesystem`）：

- 注册 7 个文件工具：`ls`、`read_file`、`write_file`、`edit_file`、`glob`、`grep`、`execute`
- `wrap_model_call`：注入文件系统提示词；若 `execute` 不可用则从工具列表过滤掉
- `wrap_tool_call`：执行工具后检查结果大小，超过 `tool_token_limit_before_evict`（默认 20000 token）则写入后端，消息替换为截断预览 + 文件引用
- 权限控制：通过 `FilesystemPermission` 规则在工具级别控制读写，子代理可继承或覆盖

**SubAgentMiddleware**（`deepagents.middleware.subagents`）：

- 注册 `task` 工具：主 Agent 调用 `task(name="researcher", task="搜索X")` 委派给子代理
- `_get_subagents()`：对每个 `SubAgent` 规范调用 `create_agent(...)` 编译为独立 `Runnable`
- 每个子代理拥有**独立的上下文窗口**——子代理内部的 ReAct 循环不污染主 Agent 的消息列表
- 默认自动创建 `general-purpose` 子代理（可禁用）

**SummarizationMiddleware**（`deepagents.middleware.summarization`）：

- `wrap_model_call`：检查当前 token 使用量，超过 85% 上下文窗口时触发自动摘要
- 摘要流程：卸载旧消息到后端 → 调用 LLM 生成摘要 → 返回 `ExtendedModelResponse` 携带摘要事件
- 并行优化（异步版）：后端写入和 LLM 摘要生成通过 `asyncio.gather` 并行执行
- 兜底机制：触发 `ContextOverflowError` 时回退到带溢出剪裁的摘要路径

**PatchToolCallsMiddleware**（`deepagents.middleware.patch_tool_calls`）：

- 修复模型中常见的畸形 tool_call（如缺失 `id`、`name` 不匹配等）
- 确保 ToolNode 能正确执行

**MemoryMiddleware**（`deepagents.middleware.memory`）：

- `before_agent`：从后端下载所有 `AGENTS.md` 记忆文件
- `modify_request`：将记忆内容注入 system_prompt（`{agent_memory}` 占位符替换）
- 支持 Anthropic prompt cache 断点

**SkillsMiddleware**（`deepagents.middleware.skills`）：

- `before_agent`：扫描后端中所有包含 `SKILL.md` 的目录，解析 YAML 前置元数据
- `modify_request`：将可用技能列表注入 system_prompt
- 多来源支持（项目技能 > 用户技能，同名后者覆盖前者）

---

## 六、内置工具对比

| 工具 | `create_agent` | `create_deep_agent` | 来源中间件 |
|------|:---:|:---:|------|
| `write_todos` | ❌ | ✅ 始终有 | TodoListMiddleware |
| `ls` | ❌ | ✅ | FilesystemMiddleware |
| `read_file` | ❌ | ✅ | FilesystemMiddleware |
| `write_file` | ❌ | ✅ | FilesystemMiddleware |
| `edit_file` | ❌ | ✅ | FilesystemMiddleware |
| `glob` | ❌ | ✅ | FilesystemMiddleware |
| `grep` | ❌ | ✅ | FilesystemMiddleware |
| `execute` | ❌ | ✅ (需 SandboxBackend) | FilesystemMiddleware |
| `task` | ❌ | ✅ (至少 1 个 general-purpose) | SubAgentMiddleware |
| 用户自定义工具 | 直接传给 `tools=` | 与内置工具**合并**，不覆盖内置 | — |

---

## 七、系统提示词差异

### create_agent

```python
# factory.py:854-859 — 最简单的处理
if isinstance(system_prompt, SystemMessage):
    system_message = system_prompt
else:
    system_message = SystemMessage(content=system_prompt)
```

直接转为 `SystemMessage`，放在消息列表最前面。没有任何默认提示词。

### create_deep_agent

有一整套**分层提示词组装机制**（`graph.py:749-755`）：

```python
base_prompt = _apply_profile_prompt(_profile, BASE_AGENT_PROMPT)
if system_prompt is None:
    final_system_prompt = base_prompt
elif isinstance(system_prompt, SystemMessage):
    # 保留用户 SystemMessage 的 cache_control 标记
    final_system_prompt = SystemMessage(
        content_blocks=[*system_prompt.content_blocks,
                        {"type": "text", "text": f"\n\n{base_prompt}"}]
    )
else:
    final_system_prompt = system_prompt + "\n\n" + base_prompt
```

#### 提示词组装顺序

```
┌──────────────────────────────────────────────────┐
│  USER  (用户 system_prompt)                       │  ← 最前面，用户指令优先级最高
│  ├─ 若为 SystemMessage: 保留 cache_control 标记   │
│  └─ 若为 None: 不出现 USER 段                     │
├──────────────────────────────────────────────────┤
│  BASE / CUSTOM (Profile.base_system_prompt)       │  ← 中间，SDK 行为指令
│  ├─ 默认: BASE_AGENT_PROMPT (110行)               │
│  └─ 若 Profile 设了 base_system_prompt: 替换 BASE │
├──────────────────────────────────────────────────┤
│  SUFFIX (Profile.system_prompt_suffix)            │  ← 最后，离对话最近，模型关注度最高
│  └─ 若 Profile 未设: 不出现 SUFFIX 段             │
└──────────────────────────────────────────────────┘
```

#### BASE_AGENT_PROMPT 内容概要（`graph.py:69-111`，共 110 行）

| 章节 | 内容 |
|------|------|
| Core Behavior | 简洁直接、不废话、不自我表扬、直接做事 |
| Professional Objectivity | 准确性优先于认可用户、礼貌地反驳错误 |
| Doing Tasks | 三步法：Understand → Act → Verify |
| When things go wrong | 反复失败时分析根因而非盲重试 |
| Clarifying Requests | 不问已知信息、用合理默认值 |
| Progress Updates | 长任务定期汇报（一句话总结做了什么+接下来做什么） |

---

## 八、子代理系统

`create_agent` 完全没有子代理概念。这是 `create_deep_agent` 独有的能力。

### 子代理生命周期

```
用户定义 SubAgent(name="researcher", system_prompt=..., tools=...)
  │
  ▼
create_deep_agent 处理 (graph.py:526-611):
  ├─ 解析 model (继承父 agent 或独立指定)
  ├─ 构建子代理专属中间件栈
  ├─ 应用 HarnessProfile
  ├─ 处理 interrupt_on 继承
  └─ 注册到 SubAgentMiddleware
        │
        ▼
SubAgentMiddleware._get_subagents():
  对每个 SubAgent 调用 create_agent(model, tools, middleware)
    → 编译为独立 Runnable
        │
        ▼
运行时:
  主 Agent 调用 task(name="researcher", task="搜索X研究论文")
    → SubAgentMiddleware.wrap_tool_call 拦截
      → 子代理独立运行 (独立上下文窗口, 独立 ReAct 循环)
        → 结果返回到主 Agent 的消息列表 (作为 ToolMessage)
```

### 三种子代理类型

| 类型 | 类 | 特性 |
|------|-----|------|
| 声明式子代理 | `SubAgent` | 声明式配置：name/description/system_prompt/tools/model，框架自动编译 |
| 预编译子代理 | `CompiledSubAgent` | 传入已编译的 `Runnable`，直接使用 |
| 异步子代理 | `AsyncSubAgent` | 通过 `graph_id`/`url` 引用远程部署的 Agent，后台执行 |

### 默认通用子代理

如果用户未传任何 `subagents`，自动创建一个 `name="general-purpose"` 的子代理：

- 继承父 Agent 的全部工具和配置
- 拥有**独立的上下文窗口**
- 可通过 `GeneralPurposeSubagentProfile(enabled=False)` 禁用

### 子代理中间件栈（比主 Agent 精简）

```python
# graph.py:620-629
gp_middleware = [
    TodoListMiddleware(),
    FilesystemMiddleware(...),
    SummarizationMiddleware(...),
    PatchToolCallsMiddleware(),
]
# + 用户的 skills (继承)
# + Profile extra_middleware
# + ToolExclusion
# + PromptCaching
```

注意子代理**不含** `SubAgentMiddleware` 和 `MemoryMiddleware` — 防止无限递归和记忆污染。

---

## 九、文件系统与后端

| 维度 | `create_agent` | `create_deep_agent` |
|------|:---:|:---:|
| 文件操作 | ❌ | ✅ 7 个文件工具 (`ls/read_file/write_file/edit_file/glob/grep/execute`) |
| 存储后端 | 无 | `StateBackend`(默认) / `FilesystemBackend` / `StoreBackend` / 复合后端 / `OpenSandbox` |
| 大输出自动管理 | ❌ | ✅ 结果超过 token 阈值自动写入后端，消息替换为预览+文件引用 |
| 沙箱执行 | ❌ | ✅ `SandboxBackendProtocol` 提供隔离的命令执行 |
| 权限控制 | ❌ | ✅ `FilesystemPermission` — 路径级别读写控制 |

### 权限继承规则

```
主 Agent 的 permissions ──→ 子代理未指定时自动继承
子代理的 permissions ──→ 优先级高于父 Agent (完全替换)
```

权限规则按声明顺序评估，**第一个匹配的规则生效**。无匹配时默认允许。

---

## 十、记忆与技能系统

### 记忆 (MemoryMiddleware)

```
启动时: before_agent() 从后端下载 AGENTS.md 文件
        → 解析文件内容 (UTF-8, 去除 HTML 注释)
        → 存入 memory_contents 字典

运行时: modify_request() 将记忆内容注入 system_prompt
        → {agent_memory} 占位符替换
        → 若为 Anthropic 模型, 在记忆段后加 cache_control 断点
```

### 技能 (SkillsMiddleware)

```
启动时: before_agent() 扫描后端中所有包含 SKILL.md 的目录
        → 下载 SKILL.md 文件
        → 解析 YAML 前置元数据 (name/description/metadata)
        → 验证名称有效性

运行时: modify_request() 注入技能列表
        → 按来源分组 (项目技能 / 用户技能)
        → 同名技能: 后者覆盖前者 (last wins)
```

这与当前项目中手工读取 `meituan-travel/SKILL.md` 的逻辑思路相同，但 `deepagents` 将其抽象成了**标准中间件**，支持多来源、自动发现、YAML 元数据解析。

---

## 十一、超时与循环控制

| 维度 | `create_agent` | `create_deep_agent` |
|------|---------------|---------------------|
| `recursion_limit` | **25** (LangGraph 默认值) | **9,999** (几乎无限) |
| 循环终止条件 | `AIMessage.tool_calls` 为空 | 同上，但配合 SummarizationMiddleware 可无限循环 |
| 自动摘要触发 | ❌ | 默认 85% token 窗口时自动触发 |
| 上下文溢出处理 | 抛出 `ContextOverflowError` | 自动触发剪裁 + 摘要兜底 |
| Token 计数器 | 无内置 | `count_tokens_approximately` (约 4 字符 ≈ 1 token) |

### 为什么 recursion_limit=9,999？

```python
# graph.py:779-787
.with_config({
    "recursion_limit": 9_999,
    ...
})
```

因为 `SummarizationMiddleware` 允许 Agent **理论上无限循环**——每次摘要后上下文窗口被清空，Agent 可以继续工作。25 轮的限制对复杂任务不够（例如大型代码重构可能需要 100+ 轮）。

---

## 十二、结构化输出

| 维度 | `create_agent` | `create_deep_agent` |
|------|---------------|---------------------|
| ToolStrategy | ✅ | ✅ 透传 |
| ProviderStrategy | ✅ (OpenAI Response API 等) | ✅ 透传 |
| AutoStrategy | ✅ (自动检测模型能力) | ✅ 透传 |
| 错误重试 | ✅ (`handle_errors` 配置) | ✅ 透传 |

`deepagents` 对 `response_format` **不做额外处理**，直接传给 `create_agent`。

---

## 十三、完整调用链对比

### create_agent 调用链

```
create_agent(model, tools, system_prompt, middleware)
  │
  ├─ ① resolve model: str → BaseChatModel (init_chat_model)
  ├─ ② convert system_prompt → SystemMessage
  ├─ ③ compose middleware hooks:
  │     ├─ _chain_model_call_handlers (wrap_model_call 链: 洋葱模型, 左→右)
  │     ├─ _chain_async_model_call_handlers (awrap_model_call 链)
  │     ├─ _chain_tool_call_wrappers (wrap_tool_call 链)
  │     └─ _chain_async_tool_call_wrappers (awrap_tool_call 链)
  ├─ ④ create ToolNode (if tools exist)
  │     └─ ToolNode(tools, wrap_tool_call, awrap_tool_call)
  ├─ ⑤ resolve state schemas: base_state + middleware.state_schema → merged TypedDict
  ├─ ⑥ build StateGraph:
  │     ├─ add_node("model", RunnableCallable(model_node, amodel_node))
  │     ├─ add_node("tools", ToolNode) [if tools exist]
  │     └─ add middleware hook nodes (before_agent/before_model/after_model/after_agent)
  ├─ ⑦ wire edges:
  │     ├─ START → entry_node
  │     ├─ model ↔ tools (conditional edges)
  │     └─ middleware chain edges (before_agent → before_model → model → after_model → after_agent → END)
  └─ ⑧ graph.compile(checkpointer, store, interrupt_before, interrupt_after, debug, name, cache, transformers)
       → CompiledStateGraph
```

### create_deep_agent 调用链

```
create_deep_agent(model, tools, system_prompt, middleware, subagents, memory, skills, backend, permissions, ...)
  │
  ├─ ① resolve model → BaseChatModel (resolve_model + HarnessProfile 匹配)
  │     └─ _harness_profile_for_model(model, model_spec)
  ├─ ② validate profile (排除受保护中间件时抛 ValueError)
  ├─ ③ apply tool description overrides (from Profile)
  ├─ ④ init backend (default: StateBackend())
  │
  ├─ ⑤ process subagents (for each SubAgent spec):
  │     ├─ resolve subagent model (继承或独立)
  │     ├─ resolve subagent profile
  │     ├─ build subagent middleware stack:
  │     │   [TodoList → Filesystem → Summarization → PatchToolCalls → Skills? → user → Profile → ToolExclusion → PromptCaching]
  │     ├─ apply excluded_middleware + verify coverage
  │     ├─ resolve permissions (继承父或覆盖)
  │     ├─ resolve interrupt_on (继承或覆盖)
  │     └─ assemble SubAgent typed dict → inline_subagents
  │
  ├─ ⑥ auto-add general-purpose subagent (unless disabled or overridden)
  │     └─ 继承父 tools/middleware/interrupt_on, 独立上下文窗口
  │
  ├─ ⑦ build main middleware stack (11-13 layers):
  │     [TodoList → Skills? → Filesystem → SubAgent → Summarization
  │      → PatchToolCalls → AsyncSubAgent? → user → Profile
  │      → ToolExclusion → PromptCaching → Memory? → HumanInTheLoop?]
  │
  ├─ ⑧ assemble system prompt:
  │     final = USER + "\n\n" + BASE(或CUSTOM) + "\n\n" + SUFFIX
  │     若 USER 是 SystemMessage: 保留 cache_control, SDk 内容作为额外 content_block 追加
  │
  ├─ ⑨ create subagent transformer factory:
  │     _subagent_factory = lambda scope: SubagentTransformer(scope, subagent_names)
  │
  └─ ⑩ call create_agent(
          model,
          system_prompt=assembled_prompt,
          tools=merged_tools,
          middleware=deepagent_middleware,
          state_schema=_DeepAgentState,
          transformers=[_subagent_factory],
          ...
        ).with_config(recursion_limit=9_999, metadata={"ls_integration": "deepagents", ...})
        → CompiledStateGraph
```

---

## 十四、配置默认值对比

| 配置项 | `create_agent` | `create_deep_agent` |
|--------|---------------|---------------------|
| 默认模型 | ❌ 无 (必传) | `claude-sonnet-4-6` (已弃用, 建议显式传入) |
| 默认 backend | ❌ 无 | `StateBackend()` (内存存储) |
| 默认 recursion_limit | 25 | 9,999 |
| 默认 system_prompt | ❌ 无 | `BASE_AGENT_PROMPT` (110 行行为指令) |
| 默认 tools | `[]` | `[write_todos, ls, read_file, write_file, edit_file, glob, grep, execute, task]` (9 个) |
| 默认中间件 | `[]` | 11 层 (见第五节) |
| `execute` 超时 | ❌ | 3600 秒 (`max_execute_timeout`) |
| 大输出驱逐阈值 | ❌ | 20000 token (工具) / 50000 token (用户消息) |
| 摘要触发阈值 | ❌ | 85% 上下文窗口 |
| 摘要保留消息数 | ❌ | 最近 20 条 (`_DEFAULT_MESSAGES_TO_KEEP`) |
| Anthropic cache 断点 | ❌ | 无条件注入 (非 Anthropic 模型静默跳过) |
| `fs_ls_depth` | ❌ | 2 (`FilesystemMiddleware`) |
| `fs_max_read_size` | ❌ | 10000 字符 (`FilesystemMiddleware`) |

---

## 十五、选择指南

| 场景 | 用 `create_agent` | 用 `create_deep_agent` |
|------|:---:|:---:|
| **简单 ReAct Agent** (如单一工具调用) | ✅ 轻量，无额外开销 | ❌ 杀鸡用牛刀 |
| **需要文件读写** | ❌ 需自己实现 | ✅ 7 个内置文件工具 |
| **长对话/多步复杂任务** | ❌ 需自己管理上下文 | ✅ 自动摘要 + DeltaChannel |
| **多 Agent 协作** | ❌ 需手工编排 StateGraph | ✅ `task` 工具一行委派 |
| **需要 shell 执行** | ❌ 需自己封装 subprocess | ✅ `execute` 工具 (需 SandboxBackend) |
| **需要记忆持久化** | ❌ 需自己实现 | ✅ `memory` 参数指向 AGENTS.md |
| **需要技能系统** | ❌ 需自己实现 | ✅ `skills` 参数指向 SKILL.md 目录 |
| **精细控制中间件顺序** | ✅ 完全控制 | ⚠️ 11 层内置，只能在固定位置插入 |
| **非 Anthropic 模型** | ✅ 无偏向 | ⚠️ 部分优化针对 Claude（但可工作） |
| **需要自定义 State Schema** | ✅ `state_schema` 参数 | ❌ 内部固定为 `_DeepAgentState` |
| **需要 interrupt_before/after** | ✅ 直接支持 | ❌ 不支持 (需通过 `interrupt_on`) |
| **作为另一个图的子图** | ✅ `name` 参数直接支持 | ✅ 支持 |
| **需要权限控制** | ❌ | ✅ `FilesystemPermission` |
| **生产环境，成本敏感** | ✅ 更少的 LLM 轮次 | ⚠️ 系统提示词 + 记忆 + 技能 ≈ 额外 2000+ token/请求 |

---

## 十六、与你当前项目的关系

你的旅行规划项目使用 `create_agent` × 3（景点搜索、天气、审查），手工实现了以下与 `deepagents` 标准能力对应的功能：

| 你的手工实现 | deepagents 等价能力 | 差异 |
|-------------|-------------------|------|
| `agents/tools.py:run_command` | `FilesystemMiddleware.execute` 工具 | 你的有命令白名单(更安全), deepagents 依赖 SandboxBackend |
| `trip_planner_agent.py` 手工读取 SKILL.md | `SkillsMiddleware` | 你的手动拼接 system_prompt, deepagents 标准化+多来源+YAML 元数据 |
| `recall_node` (SQLite 召回) | `MemoryMiddleware` | 你的用 SQLite 评分系统, deepagents 用 AGENTS.md 纯文本 |
| 9 节点 StateGraph 手工编排 | SubAgent + create_agent 嵌套 | 你的控制在图级别, deepagents 封装成"子代理"抽象 |
| `hotel_food_node` 并发子进程 | `AsyncSubAgent` 后台任务 | 你的硬编码任务列表, deepagents 由 Agent 自主决策何时委派 |
| 错误处理 + fallback | `SummarizationMiddleware` + ContextOverflowError | 你的静默兜底(之前修掉了), deepagents 自动压缩 |

如果迁移到 `create_deep_agent`，你可能得到的好处：
- 子代理做酒店/餐饮查询（独立上下文，不污染主 Agent）
- SkillsMiddleware 标准化美团 SKILL.md 加载
- 自动摘要管理长对话
- DeltaChannel 降低 checkpoint 存储成本

迁移的主要成本：
- 丢失对 StateGraph 的精细控制（9 节点 → 黑盒）
- 增加约 2000+ token 的固定 system_prompt 开销
- 各节点并行逻辑需要改写为子代理模式
- 自定义 `TripState` 字段无法直接传入（`state_schema` 参数不可用）
