"""POI相关API路由"""
import logging
from fastapi import APIRouter, HTTPException
from ...services.amap_service import get_amap_service
from ...services.unsplash_service import get_unsplash_service

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/poi", tags=["POI"])


@router.get(
    "/detail/{poi_id}",
    summary="获取POI详情",
    description="根据POI ID获取详细信息,包括图片"
)
async def get_poi_detail(poi_id: str):
    try:
        amap_service = await get_amap_service()
        result = await amap_service.get_poi_detail(poi_id)

        return {
            "success": True,
            "message": "获取POI详情成功",
            "data": result
        }
    except Exception as e:
        logger.error("获取POI详情失败: %s", str(e))
        raise HTTPException(status_code=500, detail=f"获取POI详情失败: {str(e)}")


@router.get(
    "/search",
    summary="搜索POI",
    description="根据关键词搜索POI"
)
async def search_poi(keywords: str, city: str = "北京"):
    try:
        amap_service = await get_amap_service()
        result = await amap_service.search_poi(keywords, city)

        return {
            "success": True,
            "message": "搜索成功",
            "data": result
        }
    except Exception as e:
        logger.error("搜索POI失败: %s", str(e))
        raise HTTPException(status_code=500, detail=f"搜索POI失败: {str(e)}")


@router.get(
    "/photo",
    summary="获取景点图片",
    description="根据景点名称从Unsplash获取图片"
)
async def get_attraction_photo(name: str):
    try:
        unsplash_service = get_unsplash_service()

        queries = [name, f"{name} china"]
        photo_url = None
        for query in queries:
            photo_url = await unsplash_service.get_photo_url(query)
            if photo_url:
                break

        return {
            "success": True,
            "message": "获取图片成功",
            "data": {
                "name": name,
                "photo_url": photo_url
            }
        }
    except Exception as e:
        logger.error("获取景点图片失败: %s", str(e))
        raise HTTPException(status_code=500, detail=f"获取景点图片失败: {str(e)}")
