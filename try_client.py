import asyncio
import sys
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

SERVER = str(Path(__file__).parent / "server.py")


async def main() -> None:
    city = input("Enter city name: ").strip()
    if not city:
        print("City name cannot be empty.")
        return

    params = StdioServerParameters(command=sys.executable, args=[SERVER])
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()

            tools = await session.list_tools()
            print("Tools:", [t.name for t in tools.tools])

            weather = await session.call_tool("get_weather", {"city": city})
            print(weather.content[0].text)

            forecast = await session.call_tool(
                "get_forecast", {"city": city, "days": 3}
            )
            print(forecast.content[0].text)

            earthquakes = await session.call_tool(
                "get_earthquakes",
                {
                    "city": city,
                    "radius_km": 250,
                    "days": 7,
                    "min_magnitude": 2.5,
                },
            )
            print(earthquakes.content[0].text)


asyncio.run(main())
