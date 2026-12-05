"""Next-train departures from a timetable model (not live train positions).

Source (Nov 2026 launch reports; they disagree a little, so the model takes the common values):
first train 6:00 from both ends (hexahome.in, punenow.com); last train 22:30 from Maan, 23:40 from District Court
(hexahome.in); every 6 min at peak (7:30-9:30, 17:00-20:00) and 12 min off-peak (punenow.com, talkinglands.com;
Free Press Journal says 5.5 / 10 min). Run time uses the line length at ~31 km/h average, dwell included
(about 45 min end to end).
"""
import math
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from fastapi import APIRouter, HTTPException

from . import metro

IST = ZoneInfo("Asia/Kolkata")
NOTE = "scheduled timetable, not live train positions"
NOTE_MR = "वेळापत्रकानुसार, गाड्यांची थेट जागा नाही"
FIRST = time(6, 0)
LAST = {"east": time(22, 30), "west": time(23, 40)}  # east = leaving Maan for District Court
PEAK = [(time(7, 30), time(9, 30)), (time(17, 0), time(20, 0))]
HEADWAY_PEAK, HEADWAY_OFF = 6, 12  # minutes
SPEED_KMH = 31.0

router = APIRouter()


def headway(t):
    """Minutes between trains for a terminal departure at clock time t; peak windows are [start, end)."""
    return HEADWAY_PEAK if any(a <= t < b for a, b in PEAK) else HEADWAY_OFF


def _offset(i, east):
    """Minutes a train takes from its terminal to station index i."""
    n = len(metro.STATIONS) - 1
    km = metro._CUM[i] * metro._SCALE if east else metro._CUM[n] * metro._SCALE - metro._CUM[i] * metro._SCALE
    return km / SPEED_KMH * 60


def _terminal_departures(day, east):
    t, end = datetime.combine(day, FIRST, IST), datetime.combine(day, LAST["east" if east else "west"], IST)
    while t <= end:
        yield t
        t += timedelta(minutes=headway(t.time()))


def next_trains(station, towards=None, now=None, count=3):
    """Upcoming departures at a station, per direction (or only the one towards `towards`)."""
    s = metro.find_station(station)
    if not s:
        return {"error": "unknown station", "known_stations": metro.NAMES}
    now = (now or datetime.now(IST)).astimezone(IST)
    i, last = metro.STATIONS.index(s), len(metro.STATIONS) - 1
    want = None
    if towards:
        d = metro.find_station(towards)
        if not d or d is s:
            return {"error": "unknown or same destination", "known_stations": metro.NAMES}
        want = metro.STATIONS.index(d) > i
    rows = []
    for east in (False, True):
        if (east and i == last) or (not east and i == 0) or (want is not None and want != east):
            continue  # no train leaves a terminus towards itself
        end = metro.STATIONS[last if east else 0]
        off = timedelta(minutes=_offset(i, east))
        deps = []
        for k in (-1, 0, 1):  # yesterday's late trains still reach far stations after midnight
            day = now.date() + timedelta(days=k)
            deps += [t + off for t in _terminal_departures(day, east)]
        deps = [t for t in deps if t >= now][:count]
        rows.append({
            "direction": "towards " + end["name"].split(" (")[0], "towards": end["name"].split(" (")[0],
            "towards_mr": (end.get("name_mr") or "").split(" (")[0],
            "minutes": math.floor((deps[0] - now).total_seconds() / 60),
            "seconds": round((deps[0] - now).total_seconds()),
            "time": deps[0].strftime("%H:%M"),
            "next_day": deps[0].date() != now.date(),
            "then": [t.strftime("%H:%M") for t in deps[1:]],
        })
    return {"station": s["name"], "station_mr": s.get("name_mr"), "now": now.isoformat(timespec="seconds"),
            "peak": headway(now.time()) == HEADWAY_PEAK, "scheduled": True, "note": NOTE, "note_mr": NOTE_MR,
            "departures": rows}


@router.get("/api/departures")
def departures(station: str):
    r = next_trains(station)
    if "error" in r:
        raise HTTPException(404, r["error"])
    return r
