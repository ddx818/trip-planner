"""最小 MCP 连接测试"""
import asyncio
import os

os.environ["AMAP_MAPS_API_KEY"] = "88d15c32686fee2d02900fbbc3ca479e"

async def main():
    from langchain_mcp_adapters.client import MultiServerMCPClient

    print("创建 MultiServerMCPClient...")
    client = MultiServerMCPClient({
        "amap": {
            "command": "npx",
            "args": ["amap-mcp-server"],
            "transport": "stdio",
            "env": {"AMAP_MAPS_API_KEY": os.getenv("AMAP_MAPS_API_KEY")}
        }
    })

    print("正在获取工具列表...")
    try:
        tools = await client.get_tools()
        print(f"成功! 获取到 {len(tools)} 个工具:")
        for t in tools:
            print(f"  - {t.name}: {t.description[:50] if t.description else 'N/A'}")
    except Exception as e:
        print(f"失败: {type(e).__name__}: {e}")

asyncio.run(main())
