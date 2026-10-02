"""Live facts for the PC HUD, replacing the frozen ones in its background picture:
weather, battery, CPU/RAM/disk, what's playing, today's calendar and unread messages.
"""
import asyncio
import json
import os
import time
import urllib.parse
import urllib.request

import psutil

import messaging
import pc_notify
import project_tracker

CITY = os.getenv("JARVIS_CITY", "Accra")
WEATHER_EVERY = 15 * 60  # seconds
CALENDAR_EVERY = 10 * 60

_cache: dict = {"weather": (0.0, None), "calendar": (0.0, []), "project": (0.0, None)}
_network = {"time": 0.0, "bytes": 0}  # for download speed between snapshots

# Open-Meteo weather codes -> words
_SKY = {0: "Clear", 1: "Mainly clear", 2: "Partly cloudy", 3: "Overcast", 45: "Fog", 48: "Fog",
        51: "Light drizzle", 53: "Drizzle", 55: "Heavy drizzle", 61: "Light rain", 63: "Rain",
        65: "Heavy rain", 66: "Freezing rain", 67: "Freezing rain", 71: "Light snow", 73: "Snow",
        75: "Heavy snow", 77: "Snow", 80: "Rain showers", 81: "Rain showers", 82: "Heavy showers",
        95: "Thunderstorm", 96: "Thunderstorm, hail", 99: "Thunderstorm, hail"}


def snapshot() -> dict:
    """Everything the HUD shows. Quick to call: slow parts are cached."""
    battery = psutil.sensors_battery()
    memory = psutil.virtual_memory()
    disk = psutil.disk_usage("C:/")
    return {
        "brain": os.getenv("JARVIS_BRAIN", "gemini").upper(),
        "battery": round(battery.percent) if battery else None,
        "charging": bool(battery and battery.power_plugged),
        "cpu": round(psutil.cpu_percent()),
        "ram": round(memory.percent),
        "ram_used_gb": round(memory.used / 1e9, 1),
        "disk_free": round(100 - disk.percent),
        "disk_used": round(disk.percent),
        "disk_free_gb": round(disk.free / 1e9),
        "download_kb": _download_speed(),
        "volume": _volume(),
        "playing": _now_playing(),
        "unread": sum(c["unread"] for c in list(messaging.conversations.values())),
        "recent": pc_notify.latest(3),
        "weather": _cached("weather", WEATHER_EVERY, _weather),
        "today": _cached("calendar", CALENDAR_EVERY, _today),
        "project": _cached("project", 60, project_tracker.hud_status),
    }


def _download_speed() -> int:
    """KB/s received since the last snapshot."""
    now, received = time.time(), psutil.net_io_counters().bytes_recv
    speed = 0
    if _network["time"]:
        speed = round((received - _network["bytes"]) / 1024 / max(now - _network["time"], 0.1))
    _network.update(time=now, bytes=received)
    return speed


def _volume() -> int | None:
    """The PC's speaker volume, 0-100."""
    try:
        from pycaw.pycaw import AudioUtilities
        return round(AudioUtilities.GetSpeakers().EndpointVolume.GetMasterVolumeLevelScalar() * 100)
    except Exception:
        return None


def _cached(name: str, every: int, fetch):
    fetched_at, value = _cache[name]
    if time.time() - fetched_at > every:
        try:
            value = fetch()
            _cache[name] = (time.time(), value)
        except Exception:
            _cache[name] = (time.time() - every + 60, value)  # failed: try again in a minute
    return value


def _get(url: str) -> dict:
    with urllib.request.urlopen(url, timeout=15) as response:
        return json.loads(response.read())


def _weather() -> dict:
    place = _get("https://geocoding-api.open-meteo.com/v1/search?count=1&name=" + urllib.parse.quote(CITY))
    place = place["results"][0]
    data = _get(
        "https://api.open-meteo.com/v1/forecast?timezone=auto&forecast_days=3"
        f"&latitude={place['latitude']}&longitude={place['longitude']}"
        "&current=temperature_2m,apparent_temperature,relative_humidity_2m,weather_code,wind_speed_10m"
        "&daily=weather_code,temperature_2m_max,temperature_2m_min,sunrise,sunset,precipitation_probability_max")
    now, day = data["current"], data["daily"]
    days = [{"name": "Today" if i == 0 else time.strftime("%A", time.strptime(day["time"][i], "%Y-%m-%d")),
             "high": round(day["temperature_2m_max"][i]), "low": round(day["temperature_2m_min"][i]),
             "sky": _SKY.get(day["weather_code"][i], ""), "rain": day["precipitation_probability_max"][i]}
            for i in range(3)]
    return {
        "place": f"{place['name']}, {place.get('country', '')}".strip(", "),
        "updated": time.strftime("%H:%M"),
        "temp": round(now["temperature_2m"]),
        "feels": round(now["apparent_temperature"]),
        "humidity": now["relative_humidity_2m"],
        "wind": round(now["wind_speed_10m"]),
        "sky": _SKY.get(now["weather_code"], ""),
        "sunrise": day["sunrise"][0][-5:],
        "sunset": day["sunset"][0][-5:],
        "days": days,
    }


def _today() -> list[str]:
    """Today's events from the phone calendar (needs Jarvis Link connected)."""
    if not messaging.phone_connected():
        return []
    ok, text = messaging.send_to_phone({"type": "calendar", "days": 1})
    if not ok or text.startswith("Nothing"):
        return []
    # "Fri 2 Oct 09:00-10:00: Lecture" -> "09:00 Lecture"
    events = []
    for line in text.splitlines():
        parts = line.split(" ", 3)
        if len(parts) == 4:
            when, _, title = parts[3].partition(": ")
            events.append(f"{when.split('-')[0]} {title}" if title else parts[3])
    return events[:4]


def _now_playing() -> str | None:
    """Song or video playing anywhere on the PC (Spotify, YouTube in Edge...)."""
    try:
        from winrt.windows.media.control import GlobalSystemMediaTransportControlsSessionManager as Media
    except ImportError:
        return None

    async def ask() -> str | None:
        session = (await Media.request_async()).get_current_session()
        if not session or session.get_playback_info().playback_status != 4:  # 4 = playing
            return None
        info = await session.try_get_media_properties_async()
        return f"{info.title} - {info.artist}" if info.artist else info.title

    try:
        return asyncio.run(ask())
    except Exception:
        return None
