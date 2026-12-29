"""Earthquake recording and activity alerts, built on the USGS earthquake feed.

This module does three jobs:

1. fetch   - download recent earthquakes from the USGS event service
2. record  - keep every event in a local SQLite database, so history builds up
3. analyze - turn a list of events into plain-language activity alerts

Important: the alerts describe what has ALREADY happened (strong quakes,
rising activity, aftershock sequences). Earthquakes cannot be predicted, and
nothing here claims otherwise.
"""

from __future__ import annotations

import math
import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx

USGS_URL = "https://earthquake.usgs.gov/fdsnws/event/1/query"
DEFAULT_HOURS = 76
MAX_HOURS = 720  # 30 days
AFTERSHOCK_RADIUS_KM = 100.0

DISCLAIMER = (
    "These alerts summarise recorded activity. They are not predictions: "
    "no one can currently predict when or where an earthquake will happen. "
    "For official warnings, follow USGS or your national seismology agency."
)

SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
    id          TEXT PRIMARY KEY,
    time_ms     INTEGER NOT NULL,
    magnitude   REAL NOT NULL,
    place       TEXT,
    latitude    REAL,
    longitude   REAL,
    depth_km    REAL,
    tsunami     INTEGER DEFAULT 0,
    pager_alert TEXT,
    url         TEXT,
    recorded_at TEXT NOT NULL
)
"""

UPSERT = """
INSERT INTO events
    (id, time_ms, magnitude, place, latitude, longitude, depth_km,
     tsunami, pager_alert, url, recorded_at)
VALUES
    (:id, :time_ms, :magnitude, :place, :latitude, :longitude, :depth_km,
     :tsunami, :pager_alert, :url, :recorded_at)
ON CONFLICT(id) DO UPDATE SET
    magnitude   = excluded.magnitude,
    place       = excluded.place,
    latitude    = excluded.latitude,
    longitude   = excluded.longitude,
    depth_km    = excluded.depth_km,
    tsunami     = excluded.tsunami,
    pager_alert = excluded.pager_alert,
    url         = excluded.url
"""


# --------------------------------------------------------------------------
# Database
# --------------------------------------------------------------------------


def db_path() -> Path:
    """Where the history lives. Set QUAKE_DB to use a different file."""
    override = os.environ.get("QUAKE_DB")
    if override:
        return Path(override)
    return Path.home() / ".my-mcp-server" / "quakes.db"


@contextmanager
def database():
    path = db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute(SCHEMA)
        yield conn
        conn.commit()
    finally:
        conn.close()


def save_events(events: list[dict], now: datetime | None = None) -> int:
    """Record events. Returns how many were new to the database."""
    if not events:
        return 0
    recorded_at = (now or datetime.now(timezone.utc)).isoformat(timespec="seconds")
    rows = [{**event, "recorded_at": recorded_at} for event in events]
    with database() as conn:
        before = conn.execute("SELECT COUNT(*) FROM events").fetchone()[0]
        conn.executemany(UPSERT, rows)
        after = conn.execute("SELECT COUNT(*) FROM events").fetchone()[0]
    return after - before


def load_events(
    hours: float,
    min_magnitude: float = 0.0,
    latitude: float | None = None,
    longitude: float | None = None,
    radius_km: float | None = None,
    now: datetime | None = None,
) -> list[dict]:
    """Read recorded events from the last `hours`, newest first."""
    end = now or datetime.now(timezone.utc)
    cutoff_ms = (end - timedelta(hours=hours)).timestamp() * 1000
    with database() as conn:
        rows = conn.execute(
            "SELECT * FROM events WHERE time_ms >= ? AND magnitude >= ? "
            "ORDER BY time_ms DESC",
            (cutoff_ms, min_magnitude),
        ).fetchall()
    events = [dict(row) for row in rows]
    if latitude is not None and longitude is not None and radius_km is not None:
        events = [
            e
            for e in events
            if e["latitude"] is not None
            and e["longitude"] is not None
            and distance_km(latitude, longitude, e["latitude"], e["longitude"])
            <= radius_km
        ]
    return events


def count_recorded() -> int:
    with database() as conn:
        return conn.execute("SELECT COUNT(*) FROM events").fetchone()[0]


# --------------------------------------------------------------------------
# Fetching from USGS
# --------------------------------------------------------------------------


def parse_feature(feature: dict) -> dict | None:
    """Turn one USGS GeoJSON feature into a flat dict, or None if unusable."""
    props = feature.get("properties") or {}
    coords = list((feature.get("geometry") or {}).get("coordinates") or [])
    coords += [None] * (3 - len(coords))
    longitude, latitude, depth = coords[:3]
    if feature.get("id") is None or props.get("time") is None:
        return None
    if props.get("mag") is None:
        return None
    return {
        "id": str(feature["id"]),
        "time_ms": int(props["time"]),
        "magnitude": float(props["mag"]),
        "place": props.get("place") or "Unknown location",
        "latitude": latitude,
        "longitude": longitude,
        "depth_km": depth,
        "tsunami": int(props.get("tsunami") or 0),
        "pager_alert": props.get("alert"),
        "url": props.get("url"),
    }


async def fetch_events(
    client: httpx.AsyncClient,
    hours: float,
    min_magnitude: float,
    latitude: float | None = None,
    longitude: float | None = None,
    radius_km: float | None = None,
    now: datetime | None = None,
) -> list[dict]:
    """Download earthquakes from the last `hours` (times are UTC)."""
    end = now or datetime.now(timezone.utc)
    start = end - timedelta(hours=hours)
    params: dict = {
        "format": "geojson",
        "starttime": start.strftime("%Y-%m-%dT%H:%M:%S"),
        "endtime": end.strftime("%Y-%m-%dT%H:%M:%S"),
        "minmagnitude": min_magnitude,
        "orderby": "time",
        "limit": 20000,
    }
    if latitude is not None and longitude is not None and radius_km is not None:
        params.update(
            latitude=latitude, longitude=longitude, maxradiuskm=radius_km
        )
    response = await client.get(USGS_URL, params=params)
    response.raise_for_status()
    parsed = [parse_feature(f) for f in response.json().get("features", [])]
    return [event for event in parsed if event]


# --------------------------------------------------------------------------
# Analysis
# --------------------------------------------------------------------------


def distance_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance between two points, in kilometres."""
    radius = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = p2 - p1
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * radius * math.asin(math.sqrt(a))


def format_time(time_ms: int) -> str:
    return datetime.fromtimestamp(time_ms / 1000, tz=timezone.utc).strftime(
        "%Y-%m-%d %H:%M UTC"
    )


def format_event(event: dict) -> str:
    depth = event.get("depth_km")
    depth_text = f"{depth:.0f} km deep" if depth is not None else "depth unknown"
    return (
        f"M{event['magnitude']:.1f}  {format_time(event['time_ms'])}  "
        f"{depth_text}  {event['place']}"
    )


def hours_ago(time_ms: int, now: datetime) -> str:
    hours = (now.timestamp() * 1000 - time_ms) / 3_600_000
    if hours < 1:
        return f"{max(0, round(hours * 60))} min ago"
    return f"{hours:.0f} h ago"


def classify(magnitude: float) -> tuple[str, str]:
    if magnitude >= 7.0:
        return "WARNING", "Major"
    if magnitude >= 6.0:
        return "WARNING", "Strong"
    return "WATCH", "Moderate"


def analyze(
    events: list[dict], hours: float, now: datetime | None = None
) -> list[tuple[str, str]]:
    """Return (level, message) alerts for a list of recent events.

    Levels: WARNING (strong or high-impact event), WATCH (worth keeping an
    eye on). An empty list means nothing unusual was found.
    """
    now = now or datetime.now(timezone.utc)
    now_ms = now.timestamp() * 1000
    alerts: list[tuple[str, str]] = []
    if not events:
        return alerts

    # 1. Strong earthquakes, with a count of nearby later quakes (aftershocks).
    big = sorted(
        (e for e in events if e["magnitude"] >= 5.0),
        key=lambda e: e["magnitude"],
        reverse=True,
    )[:3]
    for event in big:
        level, label = classify(event["magnitude"])
        text = (
            f"{label} earthquake: M{event['magnitude']:.1f}, {event['place']}, "
            f"{hours_ago(event['time_ms'], now)}."
        )
        if event["latitude"] is not None and event["longitude"] is not None:
            later = [
                e
                for e in events
                if e["time_ms"] > event["time_ms"]
                and e["latitude"] is not None
                and e["longitude"] is not None
                and distance_km(
                    event["latitude"],
                    event["longitude"],
                    e["latitude"],
                    e["longitude"],
                )
                <= AFTERSHOCK_RADIUS_KM
            ]
            if later:
                text += (
                    f" {len(later)} later quake(s) within "
                    f"{AFTERSHOCK_RADIUS_KM:g} km: typical aftershock activity, "
                    "which can continue for days to weeks. Larger shocks are "
                    "possible but less likely than smaller ones."
                )
        alerts.append((level, text))

    # 2. Tsunami flag and USGS PAGER impact level.
    for event in [e for e in events if e["tsunami"] == 1][:3]:
        alerts.append(
            (
                "WARNING",
                f"USGS flagged tsunami potential for M{event['magnitude']:.1f}, "
                f"{event['place']}. Follow your official tsunami warning centre.",
            )
        )
    for event in events:
        pager = (event.get("pager_alert") or "").lower()
        if pager in ("orange", "red"):
            alerts.append(
                (
                    "WARNING",
                    f"USGS PAGER impact level {pager.upper()} for "
                    f"M{event['magnitude']:.1f}, {event['place']}: significant "
                    "damage or casualties are possible.",
                )
            )
        elif pager == "yellow":
            alerts.append(
                (
                    "WATCH",
                    f"USGS PAGER impact level YELLOW for "
                    f"M{event['magnitude']:.1f}, {event['place']}: some damage "
                    "is possible.",
                )
            )

    # 3. Rising activity: the last third of the window against the rest.
    recent_hours = hours / 3
    earlier_hours = hours - recent_hours
    recent_cut = now_ms - recent_hours * 3_600_000
    recent = [e for e in events if e["time_ms"] >= recent_cut]
    earlier_count = len(events) - len(recent)
    recent_rate = len(recent) / recent_hours
    earlier_rate = max(earlier_count / earlier_hours, 1.0 / hours)
    ratio = recent_rate / earlier_rate
    if len(recent) >= 5 and ratio >= 2.0:
        alerts.append(
            (
                "WATCH",
                f"Activity rising: {len(recent)} quakes in the last "
                f"{recent_hours:.0f} h against {earlier_count} in the "
                f"{earlier_hours:.0f} h before ({ratio:.1f}x the earlier rate). "
                "This can be an aftershock sequence or a swarm. It does not "
                "mean a bigger earthquake is coming.",
            )
        )

    return alerts
