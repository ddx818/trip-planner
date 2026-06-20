"""高德地图MCP服务封装"""
import asyncio
import logging
from langchain_mcp_adapters.client import MultiServerMCPClient
from ..config import get_settings
from .retry_service import wrap_tool_with_retry

logger = logging.getLogger(__name__)

_amap_tools = None
_init_lock = asyncio.Lock()


async def get_amap_tools():
    """获取高德 MCP 工具列表(异步单例, 无竞态)"""
    global _amap_tools

    if _amap_tools is not None:
        return _amap_tools

    async with _init_lock:
        if _amap_tools is not None:
            return _amap_tools

        settings = get_settings()
        if not settings.amap_api_key:
            raise ValueError("高德地图API Key未配置,请在.env文件中设置AMAP_API_KEY")

        try:
            mcp_url = f"{settings.mcp_server_url}?key={settings.amap_api_key}"
            client = MultiServerMCPClient({
                "amap": {
                    "transport": "streamable-http",
                    "url": mcp_url
                }
            })
            _amap_tools = await client.get_tools()
            # 对每个 MCP 工具包装智能重试
            _amap_tools = [wrap_tool_with_retry(t) for t in _amap_tools]
            logger.info("高德云端 MCP 工具初始化成功, 工具数量=%d (已包装重试)", len(_amap_tools))
        except Exception as e:
            raise RuntimeError(
                f"高德云端 MCP 工具初始化失败: {e}\n"
                f"请检查 AMAP_API_KEY 配置和网络连接"
            ) from e

    return _amap_tools


class AmapService:
    """高德地图服务封装类 — 基于 LangChain BaseTool"""

    def __init__(self, tools):
        self.tools = tools
        self._tool_map = {t.name: t for t in tools}

    def _get_tool(self, name: str):
        tool = self._tool_map.get(name)
        if tool is None:
            raise ValueError(
                f"工具 '{name}' 未找到，可用工具: {list(self._tool_map.keys())}"
            )
        return tool

    async def search_poi(self, keywords: str, city: str, citylimit: bool = True) -> str:
        try:
            tool = self._get_tool("maps_text_search")
            result = await tool.ainvoke({
                "keywords": keywords,
                "city": city,
                "citylimit": str(citylimit).lower()
            })
            return str(result)
        except Exception as e:
            logger.error("POI搜索失败 (keywords=%s, city=%s): %s", keywords, city, e)
            raise

    async def get_weather(self, city: str) -> str:
        try:
            tool = self._get_tool("maps_weather")
            result = await tool.ainvoke({"city": city})
            return str(result)
        except Exception as e:
            logger.error("天气查询失败 (city=%s): %s", city, e)
            raise

    async def plan_route(
            self,
            origin_address: str,
            destination_address: str,
            origin_city: str = None,
            destination_city: str = None,
            route_type: str = "walking"
    ) -> str:
        try:
            tool_name_map = {
                "walking": "maps_direction_walking_by_address",
                "driving": "maps_direction_driving_by_address",
                "transit": "maps_direction_transit_integrated_by_address"
            }
            tool_name = tool_name_map.get(route_type, "maps_direction_walking_by_address")
            tool = self._get_tool(tool_name)

            arguments = {
                "origin_address": origin_address,
                "destination_address": destination_address
            }
            if origin_city:
                arguments["origin_city"] = origin_city
            if destination_city:
                arguments["destination_city"] = destination_city

            result = await tool.ainvoke(arguments)
            return str(result)
        except Exception as e:
            logger.error("路线规划失败 (origin=%s, dest=%s, type=%s): %s",
                         origin_address, destination_address, route_type, e)
            raise

    async def geocode(self, address: str, city: str = None) -> str:
        try:
            tool = self._get_tool("maps_geo")
            arguments = {"address": address}
            if city:
                arguments["city"] = city
            result = await tool.ainvoke(arguments)
            return str(result)
        except Exception as e:
            logger.error("地理编码失败 (address=%s, city=%s): %s", address, city, e)
            raise

    async def get_poi_detail(self, poi_id: str) -> str:
        try:
            tool = self._get_tool("maps_search_detail")
            result = await tool.ainvoke({"id": poi_id})
            return str(result)
        except Exception as e:
            logger.error("POI详情获取失败 (poi_id=%s): %s", poi_id, e)
            raise


# 全局服务实例
_amap_service = None
_service_lock = asyncio.Lock()


async def get_amap_service() -> AmapService:
    """获取高德地图服务实例(异步单例, 无竞态)"""
    global _amap_service

    if _amap_service is not None:
        return _amap_service

    async with _service_lock:
        if _amap_service is not None:
            return _amap_service
        tools = await get_amap_tools()
        _amap_service = AmapService(tools)
        logger.info("AmapService 单例创建完成")

    return _amap_service
