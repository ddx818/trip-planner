"""地图服务API路由"""
import logging
from fastapi import APIRouter, HTTPException, Query
from ...services.amap_service import get_amap_service

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/map", tags=["地图服务"])


@router.get(
    "/poi",
    summary="搜索POI",
    description="根据关键词搜索POI(兴趣点)"
)
async def search_poi(
    keywords: str = Query(..., description="搜索关键词", examples=["故宫"]),
    city: str = Query(..., description="城市", examples=["北京"]),
    citylimit: bool = Query(True, description="是否限制在城市范围内")
):
    try:
        service = await get_amap_service()
        result_text = await service.search_poi(keywords, city, citylimit)

        return {
            "success": True,
            "message": "POI搜索成功",
            "data": result_text  # 返回原始文本, 与 response_model 解耦
        }
    except Exception as e:
        logger.error("POI搜索失败: %s", str(e))
        raise HTTPException(status_code=500, detail=f"POI搜索失败: {str(e)}")


@router.get(
    "/weather",
    summary="查询天气",
    description="查询指定城市的天气信息"
)
async def get_weather(
    city: str = Query(..., description="城市名称", examples=["北京"])
):
    try:
        service = await get_amap_service()
        result_text = await service.get_weather(city)

        return {
            "success": True,
            "message": "天气查询成功",
            "data": result_text
        }
    except Exception as e:
        logger.error("天气查询失败: %s", str(e))
        raise HTTPException(status_code=500, detail=f"天气查询失败: {str(e)}")


@router.post(
    "/route",
    summary="规划路线",
    description="规划两点之间的路线"
)
async def plan_route(request):
    try:
        service = await get_amap_service()
        result_text = await service.plan_route(
            origin_address=request.origin_address,
            destination_address=request.destination_address,
            origin_city=request.origin_city,
            destination_city=request.destination_city,
            route_type=request.route_type
        )

        return {
            "success": True,
            "message": "路线规划成功",
            "data": result_text
        }
    except Exception as e:
        logger.error("路线规划失败: %s", str(e))
        raise HTTPException(status_code=500, detail=f"路线规划失败: {str(e)}")


@router.get(
    "/health",
    summary="健康检查",
    description="检查地图服务是否正常"
)
async def health_check():
    try:
        service = await get_amap_service()
        return {
            "status": "healthy",
            "service": "map-service",
            "mcp_tools_count": len(service.tools)
        }
    except Exception as e:
        raise HTTPException(status_code=503, detail=f"服务不可用: {str(e)}")
