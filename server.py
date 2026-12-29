"""A small weather and earthquake MCP server.

Tools: get_weather, get_forecast, get_earthquakes, record_earthquakes,
get_earthquake_history and get_earthquake_alerts. It also has one resource
(weather://codes) and one prompt (weather_briefing), which together show the
three things an MCP server can offer: tools, resources and prompts.

Weather data comes from Open-Meteo (https://open-meteo.com) and earthquake
data from the USGS (https://earthquake.usgs.gov). Both are free and need no
API key. The earthquake logic lives in quakes.py.
"""

import sqlite3

import httpx
from datetime import datetime, timedelta, timezone
from mcp.server.mcpserver import MCPServer

import quakes

mcp = MCPServer("weather")

GEOCODING_URL = "https://geocoding-api.open-meteo.com/v1/search"
FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
EARTHQUAKE_URL = "https://earthquake.usgs.gov/fdsnws/event/1/query"
TIMEOUT = 15.0

# WMO weather interpretation codes used by Open-Meteo.
WEATHER_CODES = {
    0: "Clear sky",
    1: "Mainly clear",
    2: "Partly cloudy",
    3: "Overcast",
    45: "Fog",
    48: "Depositing rime fog",
    51: "Light drizzle",
    53: "Moderate drizzle",
    55: "Dense drizzle",
    61: "Slight rain",
    63: "Moderate rain",
    65: "Heavy rain",
    71: "Slight snow",
    73: "Moderate snow",
    75: "Heavy snow",
    80: "Slight rain showers",
    81: "Moderate rain showers",
    82: "Violent rain showers",
    95: "Thunderstorm",
    96: "Thunderstorm with slight hail",
    99: "Thunderstorm with heavy hail",
}


def describe(code: int) -> str:
    return WEATHER_CODES.get(code, f"Unknown conditions (code {code})")


async def geocode(client: httpx.AsyncClient, city: str) -> dict:
    """Turn a city name into coordinates, or raise ValueError if not found."""
    response = await client.get(
        GEOCODING_URL, params={"name": city, "count": 1, "language": "en"}
    )
    response.raise_for_status()
    results = response.json().get("results")
    if not results:
        raise ValueError(f"Could not find a place called '{city}'.")
    return results[0]


def place_label(place: dict) -> str:
    parts = [place.get("name"), place.get("admin1"), place.get("country")]
    return ", ".join(p for p in parts if p)


@mcp.tool()
async def get_weather(city: str) -> str:
    """Get the current weather for a city.

    Args:
        city: City name, for example "Hyderabad" or "Paris".
    """
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT) as client:
            place = await geocode(client, city)
            response = await client.get(
                FORECAST_URL,
                params={
                    "latitude": place["latitude"],
                    "longitude": place["longitude"],
                    "current": "temperature_2m,relative_humidity_2m,"
                    "wind_speed_10m,weather_code",
                    "timezone": "auto",
                },
            )
            response.raise_for_status()
    except ValueError as err:
        return str(err)
    except httpx.HTTPError as err:
        return f"Weather service error: {err}"

    current = response.json()["current"]
    return (
        f"Current weather in {place_label(place)}:\n"
        f"- Conditions: {describe(current['weather_code'])}\n"
        f"- Temperature: {current['temperature_2m']} °C\n"
        f"- Humidity: {current['relative_humidity_2m']}%\n"
        f"- Wind: {current['wind_speed_10m']} km/h"
    )


@mcp.tool()
async def get_forecast(city: str, days: int = 3) -> str:
    """Get a daily forecast for a city.

    Args:
        city: City name, for example "Hyderabad" or "Paris".
        days: Number of days to forecast, from 1 to 7.
    """
    days = max(1, min(days, 7))
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT) as client:
            place = await geocode(client, city)
            response = await client.get(
                FORECAST_URL,
                params={
                    "latitude": place["latitude"],
                    "longitude": place["longitude"],
                    "daily": "weather_code,temperature_2m_max,"
                    "temperature_2m_min,precipitation_sum",
                    "forecast_days": days,
                    "timezone": "auto",
                },
            )
            response.raise_for_status()
    except ValueError as err:
        return str(err)
    except httpx.HTTPError as err:
        return f"Weather service error: {err}"

    daily = response.json()["daily"]
    lines = [f"{days}-day forecast for {place_label(place)}:"]
    for i, date in enumerate(daily["time"]):
        lines.append(
            f"- {date}: {describe(daily['weather_code'][i])}, "
            f"{daily['temperature_2m_min'][i]}–{daily['temperature_2m_max'][i]} °C, "
            f"rain {daily['precipitation_sum'][i]} mm"
        )
    return "\n".join(lines)


@mcp.tool()
async def get_earthquakes(
    city: str,
    radius_km: float = 250.0,
    days: int = 7,
    min_magnitude: float = 2.5,
) -> str:
    """Identify recent earthquakes near a city using USGS data.

    Args:
        city: City name, for example "Hyderabad" or "Tokyo".
        radius_km: Search radius from the city, in kilometres (1 to 2000).
        days: Number of recent days to search (1 to 30).
        min_magnitude: Minimum earthquake magnitude (0 to 10).
    """
    radius_km = max(1.0, min(radius_km, 2000.0))
    days = max(1, min(days, 30))
    min_magnitude = max(0.0, min(min_magnitude, 10.0))

    try:
        async with httpx.AsyncClient(timeout=TIMEOUT) as client:
            place = await geocode(client, city)
            end = datetime.now(timezone.utc)
            start = end - timedelta(days=days)
            response = await client.get(
                EARTHQUAKE_URL,
                params={
                    "format": "geojson",
                    "latitude": place["latitude"],
                    "longitude": place["longitude"],
                    "maxradiuskm": radius_km,
                    "starttime": start.date().isoformat(),
                    "endtime": end.date().isoformat(),
                    "minmagnitude": min_magnitude,
                    "orderby": "time",
                    "limit": 20,
                },
            )
            response.raise_for_status()
    except ValueError as err:
        return str(err)
    except httpx.HTTPError as err:
        return f"Earthquake service error: {err}"

    features = response.json().get("features", [])
    location = place_label(place)
    if not features:
        return (
            f"No earthquakes of magnitude {min_magnitude:g} or greater "
            f"were identified within {radius_km:g} km of {location} "
            f"in the last {days} day(s)."
        )

    lines = [
        f"{len(features)} recent earthquake(s) identified within "
        f"{radius_km:g} km of {location}:"
    ]
    for feature in features:
        properties = feature.get("properties", {})
        magnitude = properties.get("mag")
        place_name = properties.get("place", "Location unavailable")
        event_time = properties.get("time")
        if event_time is not None:
            timestamp = datetime.fromtimestamp(
                event_time / 1000, tz=timezone.utc
            ).strftime("%Y-%m-%d %H:%M UTC")
        else:
            timestamp = "Time unavailable"
        lines.append(
            f"- M {magnitude if magnitude is not None else '?'} — "
            f"{place_name}; {timestamp}"
        )
    lines.append("Source: USGS Earthquake Hazards Program.")
    return "\n".join(lines)


def default_magnitude(city: str | None) -> float:
    # A worldwide search returns thousands of tiny quakes, so start higher.
    return 2.5 if city else 4.5


def region_text(place: dict | None, radius_km: float) -> str:
    if place:
        return f"within {radius_km:g} km of {place_label(place)}"
    return "worldwide"


async def fetch_quakes(
    hours: int, min_magnitude: float, city: str | None, radius_km: float
) -> tuple[list[dict], dict | None]:
    """Download quakes from USGS, near a city if one is given."""
    async with httpx.AsyncClient(timeout=TIMEOUT) as client:
        place = await geocode(client, city) if city else None
        events = await quakes.fetch_events(
            client,
            hours,
            min_magnitude,
            latitude=place["latitude"] if place else None,
            longitude=place["longitude"] if place else None,
            radius_km=radius_km if place else None,
        )
    return events, place


def save_quietly(events: list[dict]) -> str:
    """Record events and describe the result. Never raises."""
    try:
        new = quakes.save_events(events)
        total = quakes.count_recorded()
    except (sqlite3.Error, OSError) as err:
        return f"Could not save to the history database: {err}"
    return (
        f"Recorded {new} new event(s) in {quakes.db_path()} "
        f"({total} in the history in total)."
    )


@mcp.tool()
async def record_earthquakes(
    hours: int = quakes.DEFAULT_HOURS,
    min_magnitude: float | None = None,
    city: str | None = None,
    radius_km: float = 300.0,
) -> str:
    """Download recent earthquakes from USGS and save them to a local history.

    Covers the last 76 hours by default. Run it regularly and the saved
    history grows beyond that window. Events already saved are updated, not
    duplicated.

    Args:
        hours: How many hours back to fetch (1 to 720). Default 76.
        min_magnitude: Smallest magnitude to keep. Default 4.5 worldwide, or
            2.5 when a city is given.
        city: Optional city. Leave empty to cover the whole world.
        radius_km: Search radius around the city in kilometres (1 to 2000).
    """
    hours = max(1, min(hours, quakes.MAX_HOURS))
    radius_km = max(1.0, min(radius_km, 2000.0))
    if min_magnitude is None:
        min_magnitude = default_magnitude(city)

    try:
        events, place = await fetch_quakes(hours, min_magnitude, city, radius_km)
    except ValueError as err:
        return str(err)
    except httpx.HTTPError as err:
        return f"Earthquake service error: {err}"

    lines = [
        f"Fetched {len(events)} earthquake(s) of magnitude {min_magnitude:g} or "
        f"more from the last {hours} h, {region_text(place, radius_km)}.",
        save_quietly(events),
    ]
    if events:
        lines.append("Strongest:")
        strongest = sorted(events, key=lambda e: e["magnitude"], reverse=True)[:5]
        lines.extend(f"- {quakes.format_event(e)}" for e in strongest)
    return "\n".join(lines)


@mcp.tool()
async def get_earthquake_history(
    hours: int = quakes.DEFAULT_HOURS,
    min_magnitude: float | None = None,
    city: str | None = None,
    radius_km: float = 300.0,
) -> str:
    """Show earthquakes already saved in the local history, newest first.

    This reads the saved history only. Use record_earthquakes to add new data.

    Args:
        hours: How many hours back to show (1 to 720). Default 76.
        min_magnitude: Smallest magnitude to show. Default shows everything saved.
        city: Optional city to filter by. Leave empty for all saved events.
        radius_km: Radius around the city in kilometres (1 to 2000).
    """
    hours = max(1, min(hours, quakes.MAX_HOURS))
    radius_km = max(1.0, min(radius_km, 2000.0))
    min_magnitude = 0.0 if min_magnitude is None else min_magnitude

    place = None
    if city:
        try:
            async with httpx.AsyncClient(timeout=TIMEOUT) as client:
                place = await geocode(client, city)
        except ValueError as err:
            return str(err)
        except httpx.HTTPError as err:
            return f"Could not look up '{city}': {err}"

    try:
        events = quakes.load_events(
            hours,
            min_magnitude,
            latitude=place["latitude"] if place else None,
            longitude=place["longitude"] if place else None,
            radius_km=radius_km if place else None,
        )
    except (sqlite3.Error, OSError) as err:
        return f"Could not read the history database: {err}"

    where = region_text(place, radius_km)
    if not events:
        return (
            f"No saved earthquakes of magnitude {min_magnitude:g} or more from "
            f"the last {hours} h, {where}. Run record_earthquakes first to "
            "download and save some."
        )

    shown = events[:30]
    lines = [
        f"{len(events)} saved earthquake(s) of magnitude {min_magnitude:g} or "
        f"more from the last {hours} h, {where}, newest first:"
    ]
    lines.extend(f"- {quakes.format_event(e)}" for e in shown)
    if len(events) > len(shown):
        lines.append(f"...and {len(events) - len(shown)} more.")
    return "\n".join(lines)


@mcp.tool()
async def get_earthquake_alerts(
    hours: int = quakes.DEFAULT_HOURS,
    min_magnitude: float | None = None,
    city: str | None = None,
    radius_km: float = 300.0,
) -> str:
    """Check recent earthquake activity and list any alerts.

    Downloads and saves the last 76 hours (by default), then flags strong
    earthquakes, aftershock sequences, tsunami flags, high USGS PAGER impact
    levels and sharply rising activity. These describe what has already
    happened. They are not predictions, because earthquakes cannot be predicted.

    Args:
        hours: How many hours back to analyse (1 to 720). Default 76.
        min_magnitude: Smallest magnitude to include. Default 4.5 worldwide, or
            2.5 when a city is given.
        city: Optional city. Leave empty to cover the whole world.
        radius_km: Search radius around the city in kilometres (1 to 2000).
    """
    hours = max(1, min(hours, quakes.MAX_HOURS))
    radius_km = max(1.0, min(radius_km, 2000.0))
    if min_magnitude is None:
        min_magnitude = default_magnitude(city)

    notes: list[str] = []
    place = None
    try:
        events, place = await fetch_quakes(hours, min_magnitude, city, radius_km)
        notes.append(save_quietly(events))
    except ValueError as err:
        return str(err)
    except httpx.HTTPError as err:
        if city:
            return f"Earthquake service error: {err}"
        try:
            events = quakes.load_events(hours, min_magnitude)
        except (sqlite3.Error, OSError):
            return f"Earthquake service error: {err}"
        notes.append(
            f"Could not reach USGS ({err}); using the saved history instead, "
            "which may be out of date."
        )

    lines = [
        f"Earthquake alerts for the last {hours} h, {region_text(place, radius_km)}, "
        f"magnitude {min_magnitude:g} or more ({len(events)} event(s) analysed)."
    ]
    alerts = sorted(
        quakes.analyze(events, hours), key=lambda alert: alert[0] != "WARNING"
    )
    if alerts:
        lines.extend(f"[{level}] {text}" for level, text in alerts)
    else:
        lines.append(
            "No unusual activity: no strong earthquakes, tsunami flags, high "
            "impact levels or sharp rise in activity."
        )
    if events:
        strongest = max(events, key=lambda e: e["magnitude"])
        lines.append(f"Strongest event: {quakes.format_event(strongest)}")
    lines.extend(notes)
    lines.append(quakes.DISCLAIMER)
    return "\n".join(lines)


@mcp.resource("weather://codes")
def weather_codes() -> str:
    """Reference list of the weather condition codes this server understands."""
    return "\n".join(f"{code}: {text}" for code, text in WEATHER_CODES.items())


@mcp.prompt()
def weather_briefing(city: str) -> str:
    """A reusable prompt that asks for a short weather briefing."""
    return (
        f"Use the weather tools to get the current weather and a 3-day forecast "
        f"for {city}. Then write a short briefing that says what to wear and "
        f"whether an umbrella is needed."
    )


def main() -> None:
    # stdio transport: the MCP client starts this script and talks to it
    # over standard input and output.
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
