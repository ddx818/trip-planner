"""Unsplash图片服务"""
import logging
import threading
import httpx
from typing import List, Optional
from ..config import get_settings

logger = logging.getLogger(__name__)


class UnsplashService:
    """Unsplash图片服务类"""

    def __init__(self):
        settings = get_settings()
        self.access_key = settings.unsplash_access_key
        self.base_url = "https://api.unsplash.com"

    async def search_photos(self, query: str, per_page: int = 5) -> List[dict]:
        try:
            url = f"{self.base_url}/search/photos"
            params = {
                "query": query,
                "per_page": per_page,
                "client_id": self.access_key
            }

            async with httpx.AsyncClient() as client:
                response = await client.get(url, params=params, timeout=10)
                response.raise_for_status()

            data = response.json()
            results = data.get("results", [])

            photos = []
            for photo in results:
                photos.append({
                    "id": photo.get("id"),
                    "url": photo.get("urls", {}).get("regular"),
                    "thumb": photo.get("urls", {}).get("thumb"),
                    "description": photo.get("description") or photo.get("alt_description"),
                    "photographer": photo.get("user", {}).get("name")
                })

            return photos

        except httpx.HTTPStatusError as e:
            logger.warning("Unsplash HTTP错误 (query=%s, status=%s): %s", query, e.response.status_code, e)
            return []
        except Exception as e:
            logger.warning("Unsplash搜索失败 (query=%s): %s", query, e)
            return []

    async def get_photo_url(self, query: str) -> Optional[str]:
        photos = await self.search_photos(query, per_page=1)
        if photos:
            return photos[0].get("url")
        return None


_unsplash_service: UnsplashService | None = None
_lock = threading.Lock()


def get_unsplash_service() -> UnsplashService:
    """获取Unsplash服务实例(线程安全单例)"""
    global _unsplash_service

    if _unsplash_service is not None:
        return _unsplash_service

    with _lock:
        if _unsplash_service is not None:
            return _unsplash_service
        _unsplash_service = UnsplashService()
        logger.info("UnsplashService 单例创建完成")

    return _unsplash_service
