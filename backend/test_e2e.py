"""端到端测试 - 记录完整耗时"""
import time
import httpx
import json

async def main():
    url = "http://localhost:8000/api/trip/plan"
    payload = {
        "city": "杭州",
        "start_date": "2025-06-01",
        "end_date": "2025-06-03",
        "travel_days": 3,
        "transportation": "公共交通",
        "accommodation": "经济型酒店",
        "preferences": ["自然风光"],
        "free_text_input": "",
        "visited_filter": "none"
    }

    print("=" * 60)
    print("[E2E] 发送请求...")
    print(f"      城市: {payload['city']}, 天数: {payload['travel_days']}")
    print("=" * 60)

    t_start = time.time()

    async with httpx.AsyncClient(timeout=600) as client:
        response = await client.post(url, json=payload)

    t_total = time.time() - t_start

    if response.status_code == 200:
        data = response.json()
        plan = data.get("data", {})
        print(f"\n[E2E] 总耗时: {t_total:.1f}秒")
        print(f"[E2E] success: {data.get('success')}")
        print(f"[E2E] 城市: {plan.get('city')}")
        print(f"[E2E] 天数: {len(plan.get('days', []))}")
        if plan.get('days'):
            d0 = plan['days'][0]
            print(f"[E2E] Day1 景点数: {len(d0.get('attractions',[]))}")
            for a in d0.get('attractions', []):
                route = a.get('route_from_previous', '')
                price = a.get('ticket_price', '?')
                print(f"       - {a['name']} (门票:{price}元)" + (f" 路线:{route}" if route else ""))
            if d0.get('hotel'):
                h = d0['hotel']
                print(f"       酒店: {h.get('name')} ({h.get('price_range','?')})")
    else:
        print(f"\n[E2E] 失败: {response.status_code}")
        print(response.text[:500])

import asyncio
asyncio.run(main())
