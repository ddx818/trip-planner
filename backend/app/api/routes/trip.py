"""旅行规划API路由"""
import asyncio
import json as _json
import time
import logging
from collections import defaultdict
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse
from ...models.schemas import (
    TripRequest,
    TripPlanResponse,
    TripFeedbackRequest,
    FeedbackResponse,
    PlanStatsResponse,
)
from ...agents.trip_planner_agent import get_trip_planner_graph
from ...services.memory_service import get_memory_service
from ...services.cache_service import get_cache_stats
from ...config import get_settings

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/trip", tags=["旅行规划"])

# ============ 速率限制器 ============

class RateLimiter:
    """基于滑动窗口的 IP 级别速率限制"""

    def __init__(self, max_requests: int = 10, window_seconds: int = 60):
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self._clients: dict[str, list[float]] = defaultdict(list)
        self._lock = asyncio.Lock()

    async def check(self, client_ip: str) -> bool:
        """检查是否允许请求，返回 True 表示放行"""
        now = time.time()
        async with self._lock:
            # 清理过期记录
            cutoff = now - self.window_seconds
            self._clients[client_ip] = [t for t in self._clients[client_ip] if t > cutoff]

            if len(self._clients[client_ip]) >= self.max_requests:
                return False

            self._clients[client_ip].append(now)
            return True

        # 定期清理过期客户端 (每 100 次检查触发一次)
        if len(self._clients) > 1000:
            expired = [ip for ip, times in self._clients.items() if not times]
            for ip in expired:
                del self._clients[ip]


# ============ 并发控制器 ============

class ConcurrencyLimiter:
    """基于 Semaphore 的并发请求控制"""

    def __init__(self, max_concurrent: int = 5):
        self._semaphore = asyncio.Semaphore(max_concurrent)

    async def acquire(self):
        return await self._semaphore.acquire()

    def release(self):
        self._semaphore.release()


_settings = get_settings()
_rate_limiter = RateLimiter(
    max_requests=_settings.rate_limit_requests,
    window_seconds=_settings.rate_limit_window_seconds,
)
_concurrency_limiter = ConcurrencyLimiter(
    max_concurrent=_settings.max_concurrent_requests,
)


def _get_client_ip(request: Request) -> str:
    """从请求中提取客户端 IP"""
    forwarded = request.headers.get("X-Forwarded-For")
    if forwarded:
        return forwarded.split(",")[0].strip()
    real_ip = request.headers.get("X-Real-IP")
    if real_ip:
        return real_ip.strip()
    return request.client.host if request.client else "unknown"


@router.post(
    "/plan",
    response_model=TripPlanResponse,
    summary="生成旅行计划",
    description="根据用户输入的旅行需求,生成详细的旅行计划"
)
async def plan_trip(request_data: TripRequest, request: Request):
    client_ip = _get_client_ip(request)

    # 速率限制检查
    if not await _rate_limiter.check(client_ip):
        logger.warning("速率限制触发: IP=%s", client_ip)
        raise HTTPException(
            status_code=429,
            detail=f"请求过于频繁, 请稍后再试 (每{_settings.rate_limit_window_seconds}秒最多{_settings.rate_limit_requests}次)"
        )

    # 并发控制
    await _concurrency_limiter.acquire()
    try:
        logger.info("收到旅行规划请求: city=%s, days=%d, IP=%s",
                     request_data.city, request_data.travel_days, client_ip)

        graph = await get_trip_planner_graph()
        trip_plan = await graph.plan_trip(request_data)

        logger.info("旅行计划生成成功: city=%s", request_data.city)
        return TripPlanResponse(
            success=True,
            message="旅行计划生成成功",
            data=trip_plan
        )

    except HTTPException:
        raise
    except RuntimeError as e:
        logger.error("规划失败(业务错误): %s", str(e))
        raise HTTPException(status_code=500, detail=str(e))
    except Exception as e:
        logger.error("规划失败(未知错误): %s", str(e), exc_info=True)
        raise HTTPException(status_code=500, detail=f"生成旅行计划失败: {str(e)}")
    finally:
        _concurrency_limiter.release()


@router.post(
    "/plan/stream",
    summary="生成旅行计划（SSE 流式推送）",
    description="通过 Server-Sent Events 实时推送节点执行进度, 最后返回完整行程"
)
async def plan_trip_stream(request_data: TripRequest, request: Request):
    client_ip = _get_client_ip(request)

    # 速率限制检查
    if not await _rate_limiter.check(client_ip):
        logger.warning("SSE流式-速率限制触发: IP=%s", client_ip)
        raise HTTPException(
            status_code=429,
            detail=f"请求过于频繁, 请稍后再试"
        )

    await _concurrency_limiter.acquire()

    async def event_stream():
        try:
            logger.info("收到SSE流式规划请求: city=%s, days=%d, IP=%s",
                       request_data.city, request_data.travel_days, client_ip)

            graph = await get_trip_planner_graph()
            async for event in graph.plan_trip_stream(request_data):
                yield f"data: {_json.dumps(event, ensure_ascii=False)}\n\n"
        except HTTPException:
            raise
        except RuntimeError as e:
            logger.error("SSE流式规划失败(业务错误): %s", str(e))
            yield f"data: {_json.dumps({'type': 'error', 'message': str(e)}, ensure_ascii=False)}\n\n"
        except Exception as e:
            logger.error("SSE流式规划失败(未知错误): %s", str(e), exc_info=True)
            yield f"data: {_json.dumps({'type': 'error', 'message': str(e)}, ensure_ascii=False)}\n\n"
        finally:
            _concurrency_limiter.release()

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.post(
    "/feedback",
    response_model=FeedbackResponse,
    summary="提交旅行反馈",
    description="用户在旅游结束后对酒店和餐厅进行评分(0-10分)"
)
async def submit_feedback(request: TripFeedbackRequest):
    try:
        from ...services.memory_service import get_memory_service

        svc = await get_memory_service()
        count = svc.process_feedback(request.city, request.ratings)

        logger.info("反馈已记录: city=%s, 更新 %d 条", request.city, count)
        return FeedbackResponse(
            success=True,
            message=f"反馈已记录, 更新 {count} 条评分",
            updated_count=count
        )
    except Exception as e:
        logger.error("提交反馈失败: %s", str(e))
        raise HTTPException(status_code=500, detail=f"提交反馈失败: {str(e)}")


@router.get(
    "/history",
    summary="获取历史行程",
    description="获取用户的历史旅行计划, 可按城市和状态筛选"
)
async def get_trip_history(city: str = None, status: str = None):
    try:
        from ...services.memory_service import get_memory_service

        svc = await get_memory_service()
        trips = svc.get_trip_history(city=city, status=status, limit=20)

        return {
            "success": True,
            "message": f"找到 {len(trips)} 条历史行程",
            "data": trips
        }
    except Exception as e:
        logger.error("获取历史行程失败: %s", str(e))
        raise HTTPException(status_code=500, detail=f"获取历史行程失败: {str(e)}")


@router.get(
    "/stats",
    response_model=PlanStatsResponse,
    summary="规划质量统计",
    description="返回规划完成率、评分均值、驳回率等质量指标"
)
async def get_trip_stats():
    try:
        svc = await get_memory_service()
        stats = svc.get_plan_stats()
        return PlanStatsResponse(**stats)
    except Exception as e:
        logger.error("获取统计失败: %s", str(e))
        raise HTTPException(status_code=500, detail=f"获取统计失败: {str(e)}")


@router.get(
    "/health",
    summary="健康检查",
    description="检查旅行规划服务是否正常"
)
async def health_check():
    try:
        graph = await get_trip_planner_graph()
        return {
            "status": "healthy",
            "service": "trip-planner",
            "graph_nodes": [
                "recall_plan", "recall_hotel", "search_attractions", "query_weather",
                "daily_planner", "review_agent", "route_calculator",
                "hotel_food", "final_planner", "memory"
            ],
            "tools_count": len(graph.tools),
            "circuit_breaker_open": graph._circuit_breaker.is_open,
            "cache_stats": await get_cache_stats(),
        }
    except Exception as e:
        raise HTTPException(status_code=503, detail=f"服务不可用: {str(e)}")
