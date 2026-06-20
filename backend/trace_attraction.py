"""追踪search_attractions_node: MCP工具到底返回了什么"""
import asyncio
from dotenv import load_dotenv
load_dotenv()

from app.services.amap_service import get_amap_tools

async def main():
    tools = await get_amap_tools()

    # 找到 text_search 工具
    text_search = None
    for t in tools:
        if t.name == "maps_text_search":
            text_search = t

    # 直接调工具
    print("=== 直接调用 maps_text_search ===")
    print("参数: keywords=故宫, city=北京")
    print()
    result = await text_search.ainvoke({"keywords": "故宫", "city": "北京"})
    raw = str(result)
    print(f"返回长度: {len(raw)} 字符")
    print(f"返回内容前800字符:\n{raw[:800]}")
    print(f"\n返回内容后500字符:\n{raw[-500:]}")

    # 判断: 是真实数据还是错误?
    has_error = "error" in raw.lower() and ("fail" in raw.lower() or "invalid" in raw.lower() or "nomatch" in raw.lower() or "denied" in raw.lower() or "限" in raw)
    has_pois = '"pois"' in raw or '"name"' in raw
    print(f"\n=== 判断 ===")
    print(f"包含错误信息: {has_error}")
    print(f"包含POI数据: {has_pois}")

    if has_error:
        print("[结论] 工具调用失败, 返回的是错误信息")
    elif has_pois:
        print("[结论] 工具调用成功, 拿到了真实POI数据")
    else:
        print("[结论] 返回内容格式不明, 需人工判断")

asyncio.run(main())
