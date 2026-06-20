"""测试 Unsplash 图片搜索 - 走真实接口"""
import asyncio
from dotenv import load_dotenv
load_dotenv()

from app.services.unsplash_service import get_unsplash_service

async def main():
    service = get_unsplash_service()

    # 测试1: 搜索故宫图片
    print("1. 搜索 '故宫 China landmark' ...")
    url = await service.get_photo_url("故宫 China landmark")
    print(f"   结果: {url if url else '未找到'}")

    # 测试2: 只用名称
    if not url:
        print("2. 搜索 '故宫' ...")
        url = await service.get_photo_url("故宫")
        print(f"   结果: {url if url else '未找到'}")

    # 测试3: 纯英文
    if not url:
        print("3. 搜索 'Forbidden City Beijing' ...")
        url = await service.get_photo_url("Forbidden City Beijing")
        print(f"   结果: {url if url else '未找到'}")

    if url:
        print(f"\n✅ 图片搜索正常, URL: {url}")
    else:
        print(f"\n❌ 所有关键词都未找到图片")

asyncio.run(main())
