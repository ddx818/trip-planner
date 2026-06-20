"""测试 streamable-http 连接"""
import asyncio

async def main():
    from langchain_mcp_adapters.client import MultiServerMCPClient

    print("1. 创建 MultiServerMCPClient (streamable-http 模式)...")
    client = MultiServerMCPClient({
        "amap": {
            "transport": "streamable-http",
            "url": "http://localhost:8765/mcp"
        }
    })

    print("2. 获取工具列表...")
    try:
        tools = await client.get_tools()
        print(f"3. 成功! 获取到 {len(tools)} 个工具:")
        for t in tools:
            desc = (t.description or "N/A")[:60]
            print(f"   - {t.name}: {desc}")
    except Exception as e:
        import traceback
        print(f"失败: {type(e).__name__}: {e}")
        traceback.print_exc()

asyncio.run(main())
