"""Pink Line facts and the actions the agent can take: plan a trip, sell a ticket, call a guard, file a report.

State is in memory (one Cloud Run instance, max-instances 1); it resets on restart.
"""
import hashlib
import hmac
import json
import math
import os
import secrets
import threading
import time
from pathlib import Path

DATA = json.loads((Path(__file__).resolve().parent.parent / "data" / "stations.json").read_text())
STATIONS = DATA["stations"]  # west (Maan) to east (District Court), OSM order
NAMES = [s["name"] for s in STATIONS]
LINE_KM = 23.2  # official route length (Swarajya, 1 Nov 2026); OSM straight-line chain is ~21.0 km

# Fare slabs (km upper bound, ₹). Source: Pune Metro Line 3 fare reports, Nov 2026; max ₹62 Maan to District Court.
FARE_SLABS = json.loads(os.environ.get("FARE_SLABS", "null") or "null") or [
    [2, 12], [4, 25], [8, 37], [12, 43], [99, 62]]
CLOSED = set(json.loads(os.environ.get("CLOSED_STATIONS", "[]")))

TICKET_KEY = os.environ.get("TICKET_KEY", "").encode() or secrets.token_bytes(32)


def _km(a, b):
    p1, p2 = math.radians(a["lat"]), math.radians(b["lat"])
    dp, dl = p2 - p1, math.radians(b["lon"] - a["lon"])
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * 6371.0 * math.asin(math.sqrt(h))


_CUM = [0.0]
for _i in range(1, len(STATIONS)):
    _CUM.append(_CUM[-1] + _km(STATIONS[_i - 1], STATIONS[_i]))
_SCALE = LINE_KM / _CUM[-1]


def find_station(name):
    """Match a spoken or typed station name (English or Marathi, partial) to a Pink Line station."""
    q = (name or "").strip().lower()
    if not q:  # "" is a substring of every name and would match the first station
        return None
    for s in STATIONS:
        if q in (s["name"].lower(), (s.get("name_mr") or "").lower()):
            return s
    hits = [s for s in STATIONS if q in s["name"].lower() or q in (s.get("name_mr") or "")]
    if not hits:
        hits = [s for s in STATIONS if s["name"].lower().split(" (")[0] in q]
    return min(hits, key=lambda s: len(s["name"])) if hits else None


def fare_for_km(d):
    for limit, fare in FARE_SLABS:
        if d <= limit:
            return fare
    return FARE_SLABS[-1][1]


def plan_trip(from_station, to_station):
    a, b = find_station(from_station), find_station(to_station)
    if not a or not b:
        return {"error": "unknown station", "known_stations": NAMES}
    if a is b:
        return {"error": "same station"}
    i, j = STATIONS.index(a), STATIONS.index(b)
    d = abs(_CUM[j] - _CUM[i]) * _SCALE
    path = STATIONS[min(i, j):max(i, j) + 1]
    if i > j:
        path = path[::-1]
    return {
        "from": a["name"], "to": b["name"],
        "from_mr": a.get("name_mr"), "to_mr": b.get("name_mr"),
        "direction": "towards Maan" if j < i else "towards District Court",
        "stops": abs(j - i),
        "distance_km": round(d, 1),
        "fare_inr": fare_for_km(d),
        "minutes": round(abs(j - i) * 2.2 + 1),  # shortcut: ~45 min end to end (Swarajya), not a timetable
        "path": [s["name"] for s in path],
        "closed_on_route": [s["name"] for s in path if s["name"] in CLOSED],
        "interchange": "At District Court, change to the Purple or Aqua line; tickets are separate, so buy that line's ticket there" if "District Court" in a["name"] + b["name"] else None,
    }


# ---------------- state ----------------
ORDERS, TICKETS, HELP, REPORTS, QR_PNG = {}, {}, {}, {}, {}


def _id(prefix):
    return f"{prefix}-{secrets.token_hex(3).upper()}"


def quote_ticket(session, from_station, to_station, passengers=1):
    trip = plan_trip(from_station, to_station)
    if "error" in trip:
        return trip
    if trip["closed_on_route"] and (trip["to"] in CLOSED or trip["from"] in CLOSED):
        return {"error": "station not open yet", "closed": trip["closed_on_route"]}
    n = max(1, min(int(passengers or 1), 6))
    oid = _id("ORD")
    seller = None
    if _ondc_on():  # the seller's quote is the price of record
        from . import ondc
        try:
            seller = ondc.quote(trip["from"], trip["to"], n)
        except ondc.OndcError as e:
            return {"error": "ticketing unavailable, try again", "detail": str(e)}
        trip = {**trip, "fare_inr": int(seller["unit_inr"])}
        n = seller["sel"]["count"]
    total = int(seller["total_inr"]) if seller else trip["fare_inr"] * n
    ORDERS[oid] = {"id": oid, "session": session, "trip": trip, "passengers": n, "seller": seller,
                   "total_inr": total, "status": "awaiting_payment", "created": time.time()}
    return {"order_id": oid, "from": trip["from"], "to": trip["to"], "passengers": n,
            "fare_inr": trip["fare_inr"], "total_inr": total,
            "needs_confirmation": True}


_PAY = threading.Lock()  # /pay runs in the threadpool: two taps must not issue two sets of tickets


def pay_order(order_id, session=None, gateway=False):
    """gateway=True only from a verified payment (app/payments.py); with PAYMENTS=razorpay nothing else may pay."""
    if not gateway and os.environ.get("PAYMENTS", "").strip().lower() == "razorpay":
        return {"error": "pay with the Razorpay link sent with the quote"}
    with _PAY:
        return _pay_order(order_id, session)


def _pay_order(order_id, session=None):
    o = ORDERS.get(order_id)
    if not o:
        return {"error": "no such order"}
    if session and o["session"] != session:
        return {"error": "order belongs to another rider"}
    if o["status"] == "paid":
        return {"order_id": order_id, "status": "paid", "tickets": o["tickets"]}
    tickets = []
    if o.get("seller"):
        tickets = _ondc_tickets(o)
        if isinstance(tickets, dict):
            return tickets
    for _ in range(0 if tickets else o["passengers"]):
        tid = _id("TKT")
        payload = f"{tid}|{o['trip']['from']}|{o['trip']['to']}|{int(time.time())}"
        sig = hmac.new(TICKET_KEY, payload.encode(), hashlib.sha256).hexdigest()[:16]
        t = {"id": tid, "from": o["trip"]["from"], "to": o["trip"]["to"],
             "from_mr": o["trip"]["from_mr"], "to_mr": o["trip"]["to_mr"],
             "fare_inr": o["trip"]["fare_inr"], "qr": f"{payload}|{sig}", "issued": time.time()}
        TICKETS[tid] = t
        tickets.append(t)
    o.update(status="paid", tickets=tickets, paid=time.time())
    return {"order_id": order_id, "status": "paid", "total_inr": o["total_inr"], "tickets": tickets}


def _ondc_on():
    return os.environ.get("TICKETING", "sandbox") == "ondc"


def _ondc_tickets(o):
    """confirm with the seller (after the rider paid); the seller's QR is the ticket."""
    import base64
    from . import ondc
    try:
        seller_oid, issued = ondc.confirm(o["seller"])
    except ondc.OndcError as e:
        return {"error": "ticket not issued, nothing was confirmed", "detail": str(e)}
    o["seller_order_id"] = seller_oid
    out = []
    for t in issued:
        tok = t["token"] or ""
        png = tok.startswith("iVBOR")  # the spec examples carry a base64 PNG, not a string
        tid = "TKT-" + t["number"].upper()
        rec = {"id": tid, "from": o["trip"]["from"], "to": o["trip"]["to"], "from_mr": o["trip"]["from_mr"],
               "to_mr": o["trip"]["to_mr"], "fare_inr": o["trip"]["fare_inr"], "qr": f"ONDC|{t['number']}" if png else tok,
               "issued": time.time(), "ondc": True}
        TICKETS[tid] = rec
        if png:
            QR_PNG[tid] = base64.b64decode(tok)
        out.append(rec)
    return out


def verify_ticket(qr):
    if any(t.get("ondc") and t["qr"] == qr for t in TICKETS.values()):
        return True  # shortcut: the gate should ask the seller (status API); we only know what we were issued
    payload, _, sig = qr.rpartition("|")
    good = hmac.new(TICKET_KEY, payload.encode(), hashlib.sha256).hexdigest()[:16]
    return hmac.compare_digest(sig, good)


def request_help(session, station, need, wearing=None, destination=None, language=None, photo=None, heard=None):
    s = find_station(station) or find_station("District Court")
    rid = _id("HELP")
    HELP[rid] = {"id": rid, "session": session, "station": s["name"], "station_mr": s.get("name_mr"),
                 "need": need, "wearing": wearing, "destination": destination, "language": language,
                 "heard": heard, "photo": photo, "status": "waiting", "created": time.time(), "reply": None}
    return {"request_id": rid, "station": s["name"], "status": "waiting",
            "need": need, "wearing": wearing, "destination": destination,
            "note": "The guards' screen at this station shows the request now."}


def report_issue(session, station, category, description, severity="medium", photo=None, heard=None):
    from . import reports  # reports imports metro, so import late
    return reports.file(session, station, category, description, severity, photo=photo, heard=heard)


def station_info(station):
    s = find_station(station)
    if not s:
        return {"error": "unknown station", "known_stations": NAMES}
    i = STATIONS.index(s)
    return {"name": s["name"], "name_mr": s.get("name_mr"), "position": f"{i + 1} of {len(STATIONS)} from Maan",
            "entrances": [e.get("ref") or e.get("name") for e in s.get("entrances", [])] or "not mapped",
            "open": s["name"] not in CLOSED,
            "hours": "Trains from 6:00; about every 6 minutes at peak, 12 minutes off-peak (Swarajya, Nov 2026)",
            "neighbours": [x["name"] for x in STATIONS[max(0, i - 1):i + 2] if x is not s]}
