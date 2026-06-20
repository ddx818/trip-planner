"""对比不同 Unsplash 搜索词的效果"""
import asyncio
from dotenv import load_dotenv
load_dotenv()

from app.services.unsplash_service import get_unsplash_service

async def main():
    service = get_unsplash_service()

    tests = [
        ("故宫", None),
        ("故宫 China landmark", None),
        ("Forbidden City Beijing landmark", None),
        ("西湖", None),
        ("West Lake Hangzhou China", None),
        ("长城", None),
        ("Great Wall China", None),
    ]

    for name, _ in tests:
        photos = await service.search_photos(name, per_page=2)
        if photos:
            desc = photos[0].get("description", "无描述")[:50]
            print(f"[OK] '{name}' => {desc}")
        else:
            print(f"[--] '{name}' => 无结果")

asyncio.run(main())
