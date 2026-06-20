"""测试高德API是否返回门票价格"""
import asyncio
from dotenv import load_dotenv
load_dotenv()

from app.services.amap_service import get_amap_tools

async def main():
    tools = await get_amap_tools()

    # 找到 text_search 和 search_detail 工具
    text_search = None
    search_detail = None
    for t in tools:
        if t.name == "maps_text_search":
            text_search = t
        if t.name == "maps_search_detail":
            search_detail = t

    # 1. 先搜故宫
    print("=" * 60)
    print("1. maps_text_search: 故宫")
    result = await text_search.ainvoke({"keywords": "故宫", "city": "北京"})
    text = str(result)[:2000]
    print(text)
    print()

    # 提取第一个POI的ID
    import json
    try:
        data = json.loads(text)
    except:
        # 可能不是纯JSON, 尝试提取
        import re
        match = re.search(r'"id":\s*"([^"]+)"', text)
        poi_id = match.group(1) if match else None
        if not poi_id:
            print("无法提取POI ID, 用已知的故宫ID尝试")
            poi_id = "B000A8U8X0"  # 故宫的已知ID
        else:
            poi_id = data.get("pois", [{}])[0].get("id", "B000A8U8X0")
    else:
        poi_list = data.get("pois", [])
        if poi_list:
            poi_id = poi_list[0].get("id")
            print(f"提取到POI ID: {poi_id}")
        else:
            poi_id = "B000A8U8X0"

    # 2. 查详情
    print("=" * 60)
    print(f"2. maps_search_detail: {poi_id}")
    result2 = await search_detail.ainvoke({"id": poi_id})
    print(str(result2)[:3000])

asyncio.run(main())
