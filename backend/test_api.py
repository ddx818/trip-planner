"""测试 v3 API"""
import httpx
import json

async def main():
    url = "http://localhost:8000/api/trip/plan"
    payload = {
        "city": "北京",
        "start_date": "2025-06-01",
        "end_date": "2025-06-03",
        "travel_days": 3,
        "transportation": "公共交通",
        "accommodation": "经济型酒店",
        "preferences": ["历史文化"],
        "free_text_input": ""
    }

    print(f"发送请求到 {url}...")
    async with httpx.AsyncClient(timeout=300) as client:
        try:
            response = await client.post(url, json=payload)
            print(f"状态: {response.status_code}")
            if response.status_code == 200:
                data = response.json()
                print(f"success: {data.get('success')}")
                if data.get('data'):
                    plan = data['data']
                    print(f"城市: {plan.get('city')}")
                    print(f"天数: {len(plan.get('days', []))}")
                    for day in plan.get('days', []):
                        print(f"\n  第{day['day_index']+1}天: {day['date']}")
                        for attr in day.get('attractions', []):
                            route = attr.get('route_from_previous', '')
                            print(f"    - {attr['name']} (门票: {attr.get('ticket_price', '?')}元)")
                            if route:
                                print(f"      路线: {route}")
                        if day.get('hotel'):
                            h = day['hotel']
                            print(f"    酒店: {h.get('name')} ({h.get('price_range', '?')})")
                        for meal in day.get('meals', []):
                            print(f"    {meal['type']}: {meal.get('name')} ({meal.get('estimated_cost', '?')}元)")
            else:
                print(f"响应: {response.text[:500]}")
        except Exception as e:
            print(f"错误: {e}")

import asyncio
asyncio.run(main())
