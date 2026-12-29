# my-mcp-server

A small weather server built with the official [MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk). It is meant as a first MCP project: short enough to read in one sitting, but it uses all three things an MCP server can offer.

| Kind     | Name               | What it does                                      |
| -------- | ------------------ | ------------------------------------------------- |
| Tool     | `get_weather`      | Current temperature, humidity, wind and conditions |
| Tool     | `get_forecast`     | Daily forecast for 1 to 7 days                    |
| Tool     | `get_earthquakes`  | Recent earthquakes near a city from USGS           |
| Tool     | `record_earthquakes` | Download the last 76 hours (default) of earthquakes and save them locally |
| Tool     | `get_earthquake_history` | Show the saved earthquake history, optionally near a city |
| Tool     | `get_earthquake_alerts` | Refresh the data and list activity alerts          |
| Resource | `weather://codes`  | Reference list of weather condition codes         |
| Prompt   | `weather_briefing` | Reusable prompt that asks for a short briefing    |

Weather data comes from [Open-Meteo](https://open-meteo.com), which needs no API key.
Earthquake search data comes from the [USGS Earthquake Hazards Program](https://earthquake.usgs.gov/)
and needs no API key.

## Earthquake recording and alerts

The earthquake code lives in `quakes.py`.

- `record_earthquakes` downloads the last 76 hours (change it with `hours`, up to 720) and saves every event in a local SQLite file, `~/.my-mcp-server/quakes.db`. Set the `QUAKE_DB` environment variable to use another location. Running it regularly grows the history beyond 76 hours, and events already saved are never duplicated.
- `get_earthquake_history` reads that saved history, newest first, optionally filtered by city, radius and magnitude.
- `get_earthquake_alerts` refreshes the data, then flags: strong earthquakes (M5 and above) with a count of nearby aftershocks, USGS tsunami flags, high USGS PAGER impact levels, and a sharp rise in the number of quakes.

Leave `city` empty to cover the whole world (magnitude 4.5 and above by default). With a city, the default is magnitude 2.5 and above within 300 km.

**These are not predictions.** Nobody can currently predict when or where an earthquake will happen or how big it will be. The alerts only summarise what has already been recorded. For official warnings, follow USGS or your national seismology agency.

Example questions to ask Claude once the server is connected:

- "Record the last 76 hours of earthquakes worldwide."
- "Any earthquake alerts near Tokyo?"
- "Show the saved earthquake history near Hyderabad."

## How MCP fits together

- **Client**: the AI app (for example Claude). It starts or connects to servers and decides when to call them.
- **Server**: this project. It describes what it offers and runs the code when asked.
- **Tools** are actions the model can call, **resources** are data it can read, and **prompts** are templates the user can pick.
- This server uses the **stdio** transport: the client launches `server.py` as a subprocess and they exchange JSON-RPC messages over standard input and output. That is why the server never uses `print()`; anything written to stdout would corrupt the protocol stream.

## Setup

```bash
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -e .
```

## Try it with the MCP Inspector

```bash
npx @modelcontextprotocol/inspector python server.py
```

The Inspector opens a web page where you can list the tools, call them and see the raw messages.

## Connect it to Claude Desktop

Add this to `claude_desktop_config.json` (use the full path to your Python and to `server.py`):

```json
{
  "mcpServers": {
    "weather": {
      "command": "/full/path/to/.venv/bin/python",
      "args": ["/full/path/to/server.py"]
    }
  }
}
```

Restart Claude Desktop and ask something like "What's the weather in Hyderabad?".

## Add your own tool

Decorate any function with `@mcp.tool()`. The function name becomes the tool name, the docstring becomes its description, and the type hints become its input schema.

```python
@mcp.tool()
async def get_sunrise(city: str) -> str:
    """Get today's sunrise time for a city."""
    ...
```
