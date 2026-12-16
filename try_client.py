import asyncio
import sys
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

SERVER = str(Path(__file__).parent / "server.py")


async def main() -> None:
    params = StdioServerParameters(command=sys.executable, args=[SERVER])
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()

            tools = await session.list_tools()
            print("Tools:", [t.name for t in tools.tools])

            weather = await session.call_tool("get_weather", {"city": "Hyderabad"})
            print(weather.content[0].text)

            forecast = await session.call_tool(
                "get_forecast", {"city": "Hyderabad", "days": 3}
            )
            print(forecast.content[0].text)


asyncio.run(main())
