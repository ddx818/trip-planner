"""工具调用智能重试机制 — 错误分类 + 分级策略 + 兜底降级

错误分类:
  network   — 连接失败/超时    → 指数退避重试 (1s→2s→4s)
  server    — 服务端 5xx       → 指数退避重试 (2s→4s→8s)
  rate_limit— 限流 429         → 固定间隔重试 (5s→10s→15s)
  parameter — 参数格式错误     → 不延迟, 返回错误让 Agent 修正参数
  auth      — 鉴权/Token 无效  → 立即失败, 不重试
  unknown   — 未分类错误       → 保守重试 (2s→4s), 最多 2 次

所有类型最多 3 次重试, 达到上限后返回结构化降级结果。
"""
import asyncio
import functools
import logging
import time
from typing import Any, Callable, Optional

logger = logging.getLogger(__name__)

# ============ 错误分类 ============

_AUTH_KEYWORDS = [
    "unauthorized", "403", "401", "auth", "key", "token",
    "鉴权失败", "无效的访问令牌", "未设置",
]
_PARAM_KEYWORDS = [
    "validation", "invalid", "parameter", "typeerror", "valueerror",
    "格式错误", "参数错误", "缺少必要参数",
]
_RATE_LIMIT_KEYWORDS = [
    "429", "rate limit", "too many requests", "频繁", "限流", "quota",
]
_NETWORK_KEYWORDS = [
    "connection", "network", "timeout", "timed out", "refused",
    "reset", "unreachable", "dns", "networkerror", "connecterror",
    "httpx.connecterror", "httpx.readerror", "超时",
]
_SERVER_KEYWORDS = [
    "500", "502", "503", "504", "server error",
    "internal server error", "unavailable", "bad gateway",
]


def classify_error(exception: Exception) -> str:
    """根据异常类型和消息文本分类错误类别"""
    exc_name = type(exception).__name__.lower()
    msg = str(exception).lower()

    # 先检查异常类型 (更精确)
    if exc_name in ("timeouterror", "asyncio.timeouterror"):
        return "network"

    if isinstance(exception, (ConnectionError, ConnectionRefusedError,
                               ConnectionResetError, BrokenPipeError)):
        return "network"

    if isinstance(exception, (ValueError, TypeError, KeyError, AttributeError)):
        # 先排除鉴权相关的 ValueError
        if any(kw in msg for kw in _AUTH_KEYWORDS):
            return "auth"
        return "parameter"

    # 按消息文本分类
    combined = f"{exc_name} {msg}"

    if any(kw in combined for kw in _AUTH_KEYWORDS):
        return "auth"
    if any(kw in combined for kw in _RATE_LIMIT_KEYWORDS):
        return "rate_limit"
    if any(kw in combined for kw in _NETWORK_KEYWORDS):
        return "network"
    if any(kw in combined for kw in _SERVER_KEYWORDS):
        return "server"
    if any(kw in combined for kw in _PARAM_KEYWORDS):
        return "parameter"

    return "unknown"


# ============ 重试策略 ============

RETRY_STRATEGIES = {
    "network":    {"max_retries": 3, "base_delay": 1.0, "backoff": 2.0},
    "server":     {"max_retries": 3, "base_delay": 2.0, "backoff": 2.0},
    "rate_limit": {"max_retries": 3, "base_delay": 5.0, "backoff": 1.5},
    "parameter":  {"max_retries": 1, "base_delay": 0.0, "backoff": 1.0},
    "auth":       {"max_retries": 0, "base_delay": 0.0, "backoff": 1.0},
    "unknown":    {"max_retries": 2, "base_delay": 2.0, "backoff": 2.0},
}

# ============ 兜底消息模板 ============

FALLBACK_MESSAGES = {
    "network": (
        "工具调用失败(网络问题, 已重试{N}次均失败): {error}\n"
        "建议: 检查 MCP Server 是否正常运行 (localhost:8765), 或稍后重试。"
    ),
    "server": (
        "工具调用失败(服务端错误, 已重试{N}次均失败): {error}\n"
        "建议: 高德地图服务暂时不可用, 可尝试使用已获取的部分数据继续规划。"
    ),
    "rate_limit": (
        "工具调用失败(请求过于频繁, 已重试{N}次均失败): {error}\n"
        "建议: 请等待 30 秒后再试, 或减少查询参数。"
    ),
    "parameter": (
        "工具调用失败(参数错误, 已尝试修正{N}次): {error}\n"
        "请检查参数格式并重新调用。"
    ),
    "auth": (
        "工具调用失败(鉴权错误, 不重试): {error}\n"
        "请检查 API Key 配置是否正确。"
    ),
    "unknown": (
        "工具调用失败(未知错误, 已重试{N}次): {error}\n"
        "建议: 检查服务状态后重试。"
    ),
}


def get_fallback_message(category: str, error: Exception, attempts: int) -> str:
    template = FALLBACK_MESSAGES.get(category, FALLBACK_MESSAGES["unknown"])
    return template.format(N=attempts, error=str(error)[:300])


# ============ 核心重试函数 ============

async def retry_tool_call(
    tool_ainvoke: Callable,
    args: dict,
    tool_name: str = "unknown",
    max_retries_override: Optional[int] = None,
) -> dict[str, Any]:
    """对单次工具调用执行智能重试。

    返回:
        {"success": True, "result": <原始结果>}
        {"success": False, "error": <原始异常>, "category": <类别>, "attempts": <次数>, "fallback_message": <兜底文本>}
    """
    last_exception: Optional[Exception] = None
    category = "unknown"

    for attempt in range(1, 4):  # 最多 3 轮
        try:
            result = await tool_ainvoke(**args)
            if attempt > 1:
                logger.info("工具 %s 在第 %d 次尝试后成功", tool_name, attempt)
            return {"success": True, "result": result}
        except Exception as e:
            last_exception = e
            category = classify_error(e)
            strategy = RETRY_STRATEGIES[category]

            max_retries = max_retries_override if max_retries_override is not None else strategy["max_retries"]

            if attempt > max_retries or category == "auth":
                break

            delay = strategy["base_delay"] * (strategy["backoff"] ** (attempt - 1))
            logger.warning(
                "工具 %s 第 %d/%d 次失败 (类别=%s, 延迟=%.1fs): %s",
                tool_name, attempt, max_retries, category, delay, str(e)[:120]
            )
            await asyncio.sleep(delay)

    # 所有重试均失败
    fallback = get_fallback_message(category, last_exception, attempt)
    logger.error("工具 %s 重试全部失败 (类别=%s, 共%d次): %s", tool_name, category, attempt, last_exception)
    return {
        "success": False,
        "error": last_exception,
        "category": category,
        "attempts": attempt,
        "fallback_message": fallback,
    }


def wrap_tool_with_retry(tool, max_retries_override: Optional[int] = None):
    """将 LangChain BaseTool 包装为带重试的版本。

    返回一个新的 tool 对象, 其 ainvoke 方法带有智能重试逻辑。
    对调用方(pydantic 输出的结构化结果或 ReAct agent)完全透明。
    """
    original_ainvoke = tool.ainvoke

    @functools.wraps(original_ainvoke)
    async def _retrying_ainvoke(input: Any = None, **kwargs) -> str:
        # 处理 LangChain Tool 的两种调用方式:
        #   1. tool.ainvoke({"key": "val"})  — input 是 dict
        #   2. tool.ainvoke(key="val")        — 参数展开为 kwargs
        if isinstance(input, dict):
            call_args = input
        else:
            call_args = kwargs if kwargs else {}

        result = await retry_tool_call(
            original_ainvoke,
            call_args,
            tool_name=tool.name,
            max_retries_override=max_retries_override,
        )

        if result["success"]:
            return result["result"]
        # 返回兜底消息文本, 让 Agent 可以看到并决策
        return result["fallback_message"]

    tool.ainvoke = _retrying_ainvoke
    return tool
