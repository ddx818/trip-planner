"""深入测试 MCP 连接 — 使用底层 API"""
import asyncio
import os

os.environ["AMAP_MAPS_API_KEY"] = "88d15c32686fee2d02900fbbc3ca479e"


async def main():
    from mcp.client.stdio import stdio_client
    from mcp import ClientSession, StdioServerParameters

    print("1. 创建 StdioServerParameters...")
    server_params = StdioServerParameters(
        command="uvx",
        args=["amap-mcp-server"],
        env={"AMAP_MAPS_API_KEY": os.getenv("AMAP_MAPS_API_KEY")}
    )

    print("2. 启动 stdio_client...")
    try:
        async with stdio_client(server_params) as (read, write):
            print("3. stdio_client 连接成功, 创建 session...")
            async with ClientSession(read, write) as session:
                print("4. 正在 initialize...")
                await asyncio.wait_for(session.initialize(), timeout=10.0)
                print("5. initialize 成功! 获取工具列表...")
                result = await asyncio.wait_for(session.list_tools(), timeout=10.0)
                print(f"6. 成功! {len(result.tools)} 个工具:")
                for t in result.tools:
                    print(f"   - {t.name}: {t.description[:60] if t.description else 'N/A'}")
    except asyncio.TimeoutError:
        print("超时! 10秒内未完成连接")
    except Exception as e:
        print(f"失败: {type(e).__name__}: {e}")
        import traceback
        traceback.print_exc()


asyncio.run(main())
