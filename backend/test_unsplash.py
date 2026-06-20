"""测试 Unsplash 图片搜索"""
import os

# 1. 检查 API Key
access_key = os.getenv("UNSPLASH_ACCESS_KEY", "")
print(f"1. UNSPLASH_ACCESS_KEY: {'已配置' if access_key else '未配置'}")

# 2. 直接发 HTTP 请求测试
if access_key:
    import httpx

    async def main():
        async with httpx.AsyncClient() as client:
            url = "https://api.unsplash.com/search/photos"
            params = {
                "query": "故宫 China landmark",
                "per_page": 1,
                "client_id": access_key
            }
            resp = await client.get(url, params=params, timeout=10)
            print(f"2. HTTP 状态: {resp.status_code}")
            if resp.status_code == 200:
                data = resp.json()
                results = data.get("results", [])
                if results:
                    photo = results[0]
                    print(f"3. 图片URL: {photo.get('urls', {}).get('regular', 'N/A')}")
                else:
                    print("3. 无搜索结果")
            elif resp.status_code == 401:
                print("3. 错误: API Key 无效")
            else:
                print(f"3. 错误: {resp.text[:200]}")

    import asyncio
    asyncio.run(main())
else:
    print("2. 跳过 HTTP 测试 (需要配置 UNSPLASH_ACCESS_KEY)")
    print("   Unsplash API Key: https://unsplash.com/developers")
