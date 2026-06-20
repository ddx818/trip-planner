"""追踪: POI详情接口是否返回门票价格"""
import asyncio, json
from dotenv import load_dotenv
load_dotenv()

from app.services.amap_service import get_amap_tools

async def main():
    tools = await get_amap_tools()

    text_search = None
    search_detail = None
    for t in tools:
        if t.name == "maps_text_search":
            text_search = t
        if t.name == "maps_search_detail":
            search_detail = t

    # 搜故宫
    result1 = await text_search.ainvoke({"keywords": "故宫", "city": "北京"})
    # 提取第一个文本块中的JSON
    for item in result1:
        if isinstance(item, dict) and "text" in item:
            data = json.loads(item["text"])
            pois = data.get("pois", [])
            if pois:
                poi_id = pois[0]["id"]
                poi_name = pois[0]["name"]
                print(f"POI: {poi_name} (id={poi_id})")
                break
    else:
        print("无法获取POI")
        return

    # 查详情
    print(f"\n查询详情: {poi_id}")
    result2 = await search_detail.ainvoke({"id": poi_id})
    for item in result2:
        if isinstance(item, dict) and "text" in item:
            detail = json.loads(item["text"])
            print(json.dumps(detail, ensure_ascii=False, indent=2)[:3000])

    # 搜颐和园看有没有价格
    print("\n\n=== 颐和园详情 ===")
    result3 = await text_search.ainvoke({"keywords": "颐和园", "city": "北京"})
    for item in result3:
        if isinstance(item, dict) and "text" in item:
            data = json.loads(item["text"])
            pois = data.get("pois", [])
            if pois:
                pid = pois[0]["id"]
                result4 = await search_detail.ainvoke({"id": pid})
                for item2 in result4:
                    if isinstance(item2, dict) and "text" in item2:
                        d = json.loads(item2["text"])
                        print(json.dumps(d, ensure_ascii=False, indent=2)[:3000])
                        # 检查是否有价格相关字段
                        has_price = any(k for k in d.keys() if "price" in k.lower() or "cost" in k.lower() or "ticket" in k.lower())
                        print(f"\n包含价格相关key: {has_price}")
                        print(f"所有key: {list(d.keys())}")

asyncio.run(main())
