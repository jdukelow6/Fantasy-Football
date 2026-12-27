"""Game-day weather for a team's next game.

- Schedule, kickoff time, stadium and indoor flag: ESPN's public scoreboard.
- Forecast: Open-Meteo (free, no key; hourly forecasts up to 16 days out).
Results are cached in memory for an hour.
"""
import threading
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import quote, urlencode

from sleeper import _get

ESPN_SCOREBOARD = "https://site.api.espn.com/apis/site/v2/sports/football/nfl/scoreboard"
OPEN_METEO = "https://api.open-meteo.com/v1/forecast"
GEOCODE = "https://geocoding-api.open-meteo.com/v1/search"
CACHE_SECONDS = 3600
FORECAST_DAYS = 16

# ESPN abbreviation -> Sleeper abbreviation, where they differ.
ESPN_TO_SLEEPER = {"WSH": "WAS"}

# Home stadium coordinates (used unless the game is at a neutral site).
STADIUMS = {
    "ARI": (33.5276, -112.2626), "ATL": (33.7554, -84.4008), "BAL": (39.2780, -76.6227),
    "BUF": (42.7738, -78.7870), "CAR": (35.2258, -80.8528), "CHI": (41.8623, -87.6167),
    "CIN": (39.0955, -84.5161), "CLE": (41.5061, -81.6995), "DAL": (32.7473, -97.0945),
    "DEN": (39.7439, -105.0201), "DET": (42.3400, -83.0456), "GB": (44.5013, -88.0622),
    "HOU": (29.6847, -95.4107), "IND": (39.7601, -86.1639), "JAX": (30.3239, -81.6373),
    "KC": (39.0489, -94.4839), "LV": (36.0909, -115.1833), "LAC": (33.9535, -118.3392),
    "LAR": (33.9535, -118.3392), "MIA": (25.9580, -80.2389), "MIN": (44.9737, -93.2577),
    "NE": (42.0909, -71.2643), "NO": (29.9511, -90.0812), "NYG": (40.8135, -74.0745),
    "NYJ": (40.8135, -74.0745), "PHI": (39.9008, -75.1675), "PIT": (40.4468, -80.0158),
    "SF": (37.4030, -121.9700), "SEA": (47.5952, -122.3316), "TB": (27.9759, -82.5033),
    "TEN": (36.1665, -86.7713), "WAS": (38.9077, -76.8645),
}

WMO = {
    0: "Clear", 1: "Mostly clear", 2: "Partly cloudy", 3: "Overcast", 45: "Fog", 48: "Freezing fog",
    51: "Light drizzle", 53: "Drizzle", 55: "Heavy drizzle", 56: "Freezing drizzle", 57: "Freezing drizzle",
    61: "Light rain", 63: "Rain", 65: "Heavy rain", 66: "Freezing rain", 67: "Freezing rain",
    71: "Light snow", 73: "Snow", 75: "Heavy snow", 77: "Snow grains",
    80: "Rain showers", 81: "Rain showers", 82: "Heavy rain showers", 85: "Snow showers", 86: "Heavy snow showers",
    95: "Thunderstorms", 96: "Thunderstorms with hail", 99: "Thunderstorms with hail",
}

_cache = {}
_lock = threading.Lock()


def _cached(key, fn):
    with _lock:
        hit = _cache.get(key)
        if hit and time.time() - hit[0] < CACHE_SECONDS:
            return hit[1]
    value = fn()
    with _lock:
        _cache[key] = (time.time(), value)
    return value


def _parse_time(s):
    # ESPN uses "2026-12-25T18:00Z".
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def _games(season, week):
    def fetch():
        qs = urlencode({"seasontype": 2, "week": week, "dates": season})
        data = _get(f"{ESPN_SCOREBOARD}?{qs}")
        games = []
        for ev in data.get("events", []):
            comp = (ev.get("competitions") or [{}])[0]
            teams = {}
            for c in comp.get("competitors", []):
                abbr = c.get("team", {}).get("abbreviation", "")
                teams[c.get("homeAway")] = ESPN_TO_SLEEPER.get(abbr, abbr)
            venue = comp.get("venue") or {}
            addr = venue.get("address") or {}
            games.append({
                "week": week,
                "kickoff": ev.get("date"),
                "home": teams.get("home"),
                "away": teams.get("away"),
                "completed": bool(ev.get("status", {}).get("type", {}).get("completed")),
                "neutral": bool(comp.get("neutralSite")),
                "venue": venue.get("fullName"),
                "city": addr.get("city"),
                "state": addr.get("state"),
                "country": addr.get("country"),
                "indoor": bool(venue.get("indoor")),
            })
        return games
    return _cached(("games", str(season), int(week)), fetch)


def next_game(team, season, week):
    """The team's next game that hasn't finished, looking ahead a few weeks
    (covers bye weeks)."""
    for w in range(int(week), min(int(week) + 3, 18) + 1):
        for g in _games(season, w):
            if team in (g["home"], g["away"]) and not g["completed"]:
                return g
    return None


def _coords(game):
    if not game["neutral"] and game["home"] in STADIUMS:
        return STADIUMS[game["home"]]
    if not game.get("city"):
        return None

    def fetch():
        data = _get(f"{GEOCODE}?name={quote(game['city'])}&count=1")
        res = (data.get("results") or [None])[0]
        return (res["latitude"], res["longitude"]) if res else None
    return _cached(("geo", game["city"]), fetch)


def _forecast(lat, lon, kickoff):
    start = kickoff.replace(minute=0, second=0, microsecond=0)
    end = start + timedelta(hours=3)
    qs = urlencode({
        "latitude": lat, "longitude": lon,
        "hourly": "temperature_2m,apparent_temperature,precipitation_probability,precipitation,"
                  "snowfall,weather_code,wind_speed_10m,wind_gusts_10m,is_day",
        "temperature_unit": "fahrenheit", "wind_speed_unit": "mph", "precipitation_unit": "inch",
        "timezone": "UTC",
        "start_hour": start.strftime("%Y-%m-%dT%H:%M"), "end_hour": end.strftime("%Y-%m-%dT%H:%M"),
    })
    return _cached(("wx", lat, lon, start.isoformat()), lambda: _get(f"{OPEN_METEO}?{qs}"))


def _impact(s):
    """List of {level, text}; level is high, moderate or none."""
    notes = []
    if s["wind_mph"] >= 20 or s["gust_mph"] >= 30:
        notes.append(("high", "High wind: a real downgrade for passing games and kickers."))
    elif s["wind_mph"] >= 15 or s["gust_mph"] >= 25:
        notes.append(("moderate", "Windy: slight downgrade for deep passing and long field goals."))
    if s["snow_in"] >= 0.3:
        notes.append(("high", "Snow expected: passing and kicking suffer; teams tend to run more."))
    elif s["precip_prob"] >= 60 and s["precip_in"] >= 0.1:
        notes.append(("moderate", "Rain likely: small downgrade for passing; more fumbles and drops."))
    if s["temp_f"] <= 20:
        notes.append(("moderate", "Very cold: slight downgrade for kickers and passing."))
    notes = notes or [("none", "No major weather concerns.")]
    return [{"level": lvl, "text": txt} for lvl, txt in notes]


def game_weather(team, season, week):
    if not team:
        return {"game": None, "message": "Free agent: no upcoming game."}
    game = next_game(team, season, week)
    if not game:
        return {"game": None, "message": "No upcoming game found in the next few weeks."}
    out = {"game": {**game, "opponent": game["away"] if game["home"] == team else game["home"],
                    "is_home": game["home"] == team}}
    if game["indoor"]:
        out["indoor"] = True
        out["impact"] = [{"level": "none", "text": "Indoor stadium (or roof likely closed): weather won't affect this game."}]
        return out
    kickoff = _parse_time(game["kickoff"])
    now = datetime.now(timezone.utc)
    if kickoff - now > timedelta(days=FORECAST_DAYS - 1):
        out["message"] = "Too far out for a forecast yet (available about 15 days before kickoff)."
        return out
    coords = _coords(game)
    if not coords:
        out["message"] = "Couldn't find the stadium location for a forecast."
        return out
    h = _forecast(*coords, kickoff).get("hourly") or {}
    if not h.get("time"):
        out["message"] = "No forecast available for kickoff time."
        return out

    def vals(k):
        return [v for v in h.get(k, []) if v is not None]
    summary = {
        "temp_f": round(vals("temperature_2m")[0]),
        "feels_like_f": round(vals("apparent_temperature")[0]),
        "condition": WMO.get((vals("weather_code") or [None])[0], "Unknown"),  # at kickoff
        "code": (vals("weather_code") or [None])[0],
        "is_day": bool((vals("is_day") or [1])[0]),
        "wind_mph": round(max(vals("wind_speed_10m") or [0])),
        "gust_mph": round(max(vals("wind_gusts_10m") or [0])),
        "precip_prob": round(max(vals("precipitation_probability") or [0])),
        "precip_in": round(sum(vals("precipitation")), 2),
        "snow_in": round(sum(vals("snowfall")), 1),  # inches, since precipitation_unit=inch
    }
    out["forecast"] = summary
    out["hourly"] = [
        {"time": t + "Z", "temp_f": round(h["temperature_2m"][i]), "wind_mph": round(h["wind_speed_10m"][i]),
         "precip_prob": h["precipitation_probability"][i], "condition": WMO.get(h["weather_code"][i], ""),
         "code": h["weather_code"][i], "is_day": bool((h.get("is_day") or [1] * len(h["time"]))[i])}
        for i, t in enumerate(h["time"])
    ]
    out["impact"] = _impact(summary)
    out["source"] = "Forecast: Open-Meteo.com · Schedule: ESPN"
    return out
